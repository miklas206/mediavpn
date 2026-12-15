"""A search observation never joins the user's queue or mounts user data."""

import base64
import io
import json
import re
import socket
import tarfile
import time
from contextlib import suppress

from fastapi import HTTPException

from .peer_measurement import SECONDS, TOPIC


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
    # Delivered into private tmpfs. Docker never receives the hash as a label,
    # command-line argument, build input, environment variable or log message.
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        entry = tarfile.TarInfo("observation")
        entry.size = len(identifier)
        entry.mode = 0o400
        entry.uid = entry.gid = 1000
        archive.addfile(entry, io.BytesIO(identifier.encode("ascii")))
    if not helper.put_archive("/tmp", buf.getvalue()):
        raise RuntimeError("Observation not delivered")


def helper_image(client):
    host = socket.gethostname()
    if not re.fullmatch(r"[a-f0-9]{12,64}", host):
        raise ValueError("Expected a managed Docker hostname")
    app = client.containers.get(host)
    image = app.attrs["Image"]
    if not app.id.startswith(host) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("MediaVPN image not identified")
    return image


def sample(client, vpn_id, identifier, still_ready):
    from docker.errors import DockerException

    if not re.fullmatch("[a-f0-9]{64}", vpn_id):
        raise ValueError("A verified Docker network namespace is required")
    image = helper_image(client)
    if not still_ready():
        raise HTTPException(409, "VPN verification expired")
    helper = client.containers.run(
        image,
        entrypoint=["python", "-I", "-B", "-m", "mediavpn.peer_measurement"],
        command=[],
        network_mode="container:" + vpn_id,
        user="1000:1000",
        read_only=True,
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


def probe(seedbox, identifier):
    from docker.errors import DockerException

    if (
        not isinstance(identifier, str)
        or not TOPIC.fullmatch(identifier)
        or not identifier.strip("0")
    ):
        raise HTTPException(422, "Invalid observation topic")
    start = time.monotonic()

    def reply(result):
        data = {
            **observation(result),
            "checkedAt": time.time(),
            "durationMs": int(1000 * (time.monotonic() - start)),
        }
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
            known = current(client, identifier, seedbox.execute)

        def verified():
            with seedbox.lock:
                state = seedbox.status(verify_client=False)
                if not state["ready"] or state.get("profileId") != profile:
                    return False
                active = seedbox.runtime.container(profile)
                active.reload()
                return seedbox.generation(active) == generation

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
