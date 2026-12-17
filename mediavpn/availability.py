"""A search observation never joins the user's queue or mounts user data."""

import base64
import hashlib
import ipaddress
import json
import re
import socket
import struct
import time
from contextlib import suppress

from fastapi import HTTPException

from .peer_measurement import SECONDS, valid_group


def observation(value):
    """Only return evidence fields. Never include client or peer identities."""
    if isinstance(value, dict):
        state = value.get("status")
        if state == "seeder" and type(value.get("seeds")) is int and value["seeds"] > 0:
            return {"status": "seeder", "seeds": value["seeds"], "percent": 100}
        if state == "complete" and value.get("percent") == 100:
            return {"status": state, "percent": 100}
        if (
            state == "partial"
            and type(value.get("percent")) is int
            and 0 <= value["percent"] < 100
        ):
            return {"status": state, "percent": value["percent"]}
        if state == "unknown" and value.get("reason") in (
            "metadata",
            "private",
            "timeout",
            "busy",
            "unavailable",
        ):
            return {"status": state, "reason": value["reason"]}
    return {"status": "unknown", "reason": "unavailable"}


def current(client, identifier, execute):
    reply = execute(client, "torrents/info", "GET", {"hashes": identifier[:40]})
    for row in json.loads(base64.b64decode(reply["body"], validate=True)):
        if not isinstance(row, dict) or identifier not in (
            row.get("hash"),
            row.get("infohash_v1"),
            row.get("infohash_v2"),
        ):
            continue
        if row.get("num_seeds", 0) > 0:
            return observation({"status": "seeder", "seeds": row["num_seeds"]})
        value = row.get("availability")
        if type(value) in (float, int) and row.get("num_leechs", 0) > 0:
            if value >= 1:
                return {"status": "complete", "percent": 100}
            if value > 0:
                return {"status": "partial", "percent": int(100 * value)}
    return None


def send_topic(helper, identifier):
    # Keep the root filesystem read-only. An observation topic is never a
    # command-line argument, build input, environment variable or log message.
    stream = helper.attach_socket(
        params={"stdin": 1, "stdout": 0, "stderr": 0, "stream": 1}
    )
    try:
        channel = getattr(stream, "_sock", stream)
        channel.settimeout(4)
        channel.sendall((identifier + "\n").encode("ascii"))
        channel.shutdown(socket.SHUT_WR)
    finally:
        stream.close()


def helper_image(client):
    host = socket.gethostname()
    if not re.fullmatch(r"[a-f0-9]{12,64}", host):
        raise ValueError("Expected a managed Docker hostname")
    app = client.containers.get(host)
    image = app.attrs["Image"]
    if not app.id.startswith(host) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("MediaVPN image not identified")
    return image


def batch_stream(helper, identifiers, still_ready, limit=1024**2):
    # Docker multiplexes stdout in frames. Keep names off disk and out of
    # Docker logs. Bound the total irrespective of the number of frames.
    stream = helper.attach_socket(
        params={"stdin": 1, "stdout": 1, "stderr": 0, "stream": 1}
    )
    try:
        channel = getattr(stream, "_sock", stream)
        channel.settimeout(0.5)
        channel.sendall((json.dumps(identifiers) + "\n").encode("ascii"))
        deadline = time.monotonic() + SECONDS + 6
        next_check = 0
        data = bytearray()
        output = bytearray()
        while time.monotonic() < deadline:
            if time.monotonic() >= next_check:
                if not still_ready():
                    raise HTTPException(409, "VPN verification expired")
                next_check = time.monotonic() + 2
            try:
                chunk = channel.recv(65536)
            except TimeoutError:
                continue
            if not chunk:
                raise ValueError("Observation incomplete")
            data.extend(chunk)
            while len(data) >= 8:
                kind, length = struct.unpack_from(">BxxxI", data)
                if kind != 1 or length + len(output) > limit:
                    raise ValueError("Unexpected observation frame")
                if len(data) < length + 8:
                    break
                output.extend(data[8:length + 8])
                del data[:length + 8]
                if output.endswith(b"\n"):
                    return json.loads(output)
        return {"status": "unknown", "reason": "timeout"}
    finally:
        stream.close()


def sample(client, vpn_id, identifier, still_ready, assist=False):
    from docker.errors import DockerException

    if not re.fullmatch("[a-f0-9]{64}", vpn_id):
        raise ValueError("A verified Docker network namespace is required")
    image = helper_image(client)
    if not still_ready():
        raise HTTPException(409, "VPN verification expired")
    batch = isinstance(identifier, list)
    helper = client.containers.run(
        image,
        entrypoint=["python", "-I", "-B", "-m", "mediavpn.peer_measurement"],
        command=["--assist"] if assist else ["--batch"] if batch else [],
        **({"log_config": {"type": "none"}} if batch else {}),
        network_mode="container:" + vpn_id,
        user="1000:1000",
        read_only=True,
        stdin_open=True,
        tmpfs={"/tmp": "rw,nosuid,nodev,noexec,size=8m,mode=1777"},
        cap_drop=["ALL"],
        security_opt=["no-new-privileges:true"],
        mem_limit="192m",
        pids_limit=48,
        nano_cpus=500_000_000,
        healthcheck={"test": ["NONE"]},
        detach=True,
        auto_remove=True,
        labels={"org.mediahub.mediavpn.peer-observation": "1"},
    )
    try:
        if assist:
            return batch_stream(helper, identifier, still_ready, limit=3 * 1024**2)
        if batch:
            return batch_stream(helper, identifier, still_ready)
        send_topic(helper, identifier)
        deadline = time.monotonic() + SECONDS + 6
        next_check = 0
        while time.monotonic() < deadline:
            if time.monotonic() >= next_check:
                if not still_ready():
                    raise HTTPException(409, "VPN verification expired")
                next_check = time.monotonic() + 2
            line = helper.logs(stdout=True, stderr=False, tail=1)
            if line and len(line) < 1024:
                return observation(json.loads(line))
            time.sleep(0.4)
        return {"status": "unknown", "reason": "timeout"}
    finally:
        # Docker may already have auto-removed the observation on timeout.
        with suppress(DockerException, OSError):
            helper.kill()


def validate_public(seedbox, client, identifier, added):
    reply = seedbox.execute(client, "torrents/info", "GET", {"hashes": identifier, "filter": "all"})
    rows = json.loads(base64.b64decode(reply["body"], validate=True))
    if added is None and rows == []:
        return
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise HTTPException(409, "Public source is no longer available")
    row = rows[0]
    if (added is None or row.get("added_on") != added or row.get("private") is not False
            or row.get("hash") != identifier or row.get("infohash_v1") != identifier
            or row.get("has_metadata") is not True
            or row.get("state") not in {"downloading", "stalledDL", "forcedDL"}):
        raise HTTPException(409, "Cannot refresh this torrent")


def public_peers(values):
    result = []
    for entry in values[:32] if isinstance(values, list) else []:
        if not isinstance(entry, list) or len(entry) != 2:
            continue
        ip, port = entry
        if not isinstance(ip, str) or type(port) is not int or not 1024 <= port <= 65535:
            continue
        try:
            address = ipaddress.IPv4Address(ip)
        except ValueError:
            continue
        if address.is_global and not address.is_multicast and not address.is_reserved:
            result.append(f"{address}:{port}")
    return list(dict.fromkeys(result))[:12]


def assist_result(seedbox, client, identifier, added, value):
    item = value[0] if isinstance(value, list) and len(value) == 1 else {}
    result = observation(item)
    if not isinstance(item, dict) or result.get("reason") == "private":
        return result
    raw = base64.b64decode(item.get("info", ""), validate=True)
    if (not raw.startswith(b"d") or not raw.endswith(b"e") or len(raw) > 2 * 1024**2
            or hashlib.sha1(raw, usedforsecurity=False).hexdigest() != identifier):
        return result
    if added is None:
        return {**result, "base64": base64.b64encode(b"d4:info" + raw + b"e").decode()}
    # Only feed back outbound public endpoints observed for this exact public
    # topic by our own helper. No browser-provided peer or address is accepted.
    endpoints = public_peers(item.get("endpoints"))
    if endpoints:
        seedbox.execute(client, "torrents/addPeers", "POST",
                        {"hashes": identifier, "peers": "|".join(endpoints)})
    return {**result, "offered": len(endpoints)}


def probe(seedbox, identifier, *, assist=False, added=None):
    from docker.errors import DockerException

    batch = isinstance(identifier, list)
    topics = identifier if batch else [identifier]
    if not valid_group(topics):
        raise HTTPException(422, "Invalid observation topic")
    start = time.monotonic()

    def reply(result):
        timing = {
            "checkedAt": time.time(),
            "durationMs": int(1000 * (time.monotonic() - start)),
        }
        if assist:
            data = {**result, **timing}
        elif batch:
            values = result if isinstance(result, list) else [result] * len(topics)
            if len(values) != len(topics):
                raise ValueError("Unexpected observation count")
            rows = []
            for item in values:
                row = {**observation(item), **timing}
                if (isinstance(item, dict) and row.get("reason") != "private"
                        and isinstance(item.get("files"), list)):
                    files = item["files"][:512]
                    count = item.get("fileCount")
                    if type(count) is int and len(files) <= count <= 1000000:
                        row.update(files=[{"path": f["path"], "size": f["size"]} for f in files],
                                   fileCount=count, truncated=count > len(files))
                rows.append(row)
            data = {"observations": rows}
        else:
            data = {**observation(result), **timing}
        return {
            "status": 200,
            "body": base64.b64encode(json.dumps(data).encode()).decode(),
        }

    if not seedbox.probe_slot.acquire(blocking=False):
        return reply({"status": "unknown", "reason": "busy"})
    try:
        # Keep the normal RPC lock available for queue controls and disconnects.
        with seedbox.lock:
            status = seedbox.status()
            if not status["ready"]:
                raise HTTPException(409, "VPN verification expired")
            profile = status["profileId"]
            vpn = seedbox.runtime.container(profile)
            vpn.reload()
            generation = seedbox.generation(vpn)
            client = seedbox.child()
            if assist:
                validate_public(seedbox, client, identifier, added)
            known = None if batch or assist else current(client, identifier, seedbox.execute)

        def verified():
            with seedbox.lock:
                state = seedbox.status(verify_client=False)
                if not state["ready"] or state.get("profileId") != profile:
                    return False
                active = seedbox.runtime.container(profile)
                active.reload()
                return seedbox.generation(active) == generation

        if assist:
            value = sample(seedbox.runtime.docker(), vpn.id, [identifier], verified, assist=True)
            with seedbox.lock:
                if not verified() or not seedbox.status()["ready"] or seedbox.child().id != client.id:
                    raise HTTPException(409, "VPN verification expired")
                validate_public(seedbox, client, identifier, added)
                value = assist_result(seedbox, client, identifier, added, value)
        else:
            value = known or sample(seedbox.runtime.docker(), vpn.id, identifier, verified)
        if not verified():
            raise HTTPException(409, "VPN verification expired")
        return reply(value)
    except HTTPException:
        raise
    except (
        DockerException,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        RuntimeError,
    ):
        return reply({"status": "unknown", "reason": "unavailable"})
    finally:
        seedbox.probe_slot.release()
