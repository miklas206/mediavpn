"""One disposable, metadata-only observation in the verified tunnel namespace."""

import base64
import json
import re
import signal
import socket
import sys
import time

SECONDS = 16
TOPIC = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def coverage(counts):
    # A peer can provide many pieces already offered by another peer. Only
    # count distinct pieces within one sample, never across observations.
    if not counts:
        return {"status": "unknown", "reason": "metadata"}
    found = sum(1 for count in counts if count > 0)
    return {
        "status": "complete" if found == len(counts) else "partial",
        "percent": found * 100 // len(counts),
    }


def parameters(lt, identifier):
    if not TOPIC.fullmatch(identifier) or not identifier.strip("0"):
        raise ValueError("Invalid info hash")
    prefix = "urn:btih:" if len(identifier) == 40 else "urn:btmh:1220"
    item = lt.parse_magnet_uri("magnet:?xt=" + prefix + identifier)
    item.save_path = "/tmp"
    flags = lt.torrent_flags
    item.flags &= ~(flags.auto_managed | flags.paused)
    item.flags |= (
        flags.upload_mode
        | flags.default_dont_download
        | flags.disable_lsd
        | flags.override_trackers
        | flags.override_web_seeds
    )
    item.trackers = []
    item.url_seeds = []
    item.http_seeds = []
    return item


def tunnel_session(lt):
    # No system interface fallback, discovery on the LAN, port mappings or
    # browser-supplied trackers, web seeds or peers.
    socket.if_nametoindex("tun0")
    session = lt.session(
        {
            "listen_interfaces": "tun0:0",
            "outgoing_interfaces": "tun0",
            "listen_system_port_fallback": False,
            "enable_lsd": False,
            "enable_natpmp": False,
            "enable_upnp": False,
            "enable_incoming_tcp": False,
            "enable_incoming_utp": False,
            "ssrf_mitigation": True,
            "enable_dht": False,
            "connections_limit": 40,
            "close_redundant_connections": False,
            "max_metadata_size": 4 * 1024**2,
        }
    )
    import ipaddress

    blocked = lt.ip_filter()
    for network in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/3",
        "::/0",
    ):
        net = ipaddress.ip_network(network)
        blocked.add_rule(str(net.network_address), str(net.broadcast_address), 1)
    session.set_ip_filter(blocked)
    actual = session.get_settings()
    if (
        actual["outgoing_interfaces"] != "tun0"
        or actual["listen_interfaces"] != "tun0:0"
    ):
        raise RuntimeError("VPN binding missing")
    session.apply_settings({"enable_dht": True})
    return session


def valid_group(values):
    return (
        isinstance(values, list) and 1 <= len(values) <= 6
        and all(isinstance(v, str) and TOPIC.fullmatch(v) and v.strip("0") for v in values)
        and len(set(values)) == len(values)
    )


def manifest(info):
    storage = info.files()
    result = []
    remaining, total = 96 * 1024, 0
    for i in range(storage.num_files()):
        if storage.file_flags(i) & (storage.flag_pad_file | storage.flag_symlink):
            continue
        total += 1
        if remaining <= 0 or len(result) >= 512:
            continue
        path = storage.file_path(i)
        if (len(path) > 1024 or any(p in {"", ".", ".."} for p in path.split("/"))
                or re.search(r"[\\\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]|^[a-zA-Z]:", path)):
            continue
        entry = {"path": path, "size": storage.file_size(i)}
        remaining -= len(json.dumps(entry)) + 2
        if remaining >= 0:
            result.append(entry)
    return {"files": result, "fileCount": total, "truncated": total != len(result)}


def helper_metadata(handle, info):
    # The disposable client has no mounted user data. Return only the info
    # dictionary, without a provider's announce URLs, web seeds or passkeys.
    if info.priv():
        return {}
    raw = bytes(info.info_section())
    if not raw.startswith(b"d") or not 1 <= len(raw) <= 2 * 1024**2:
        return {}
    peers = []
    for peer in handle.get_peer_info()[:32]:
        ip, port = peer.ip
        if peer.flags & peer.outgoing_connection:
            peers.append([ip, port])
    return {"info": base64.b64encode(raw).decode(), "endpoints": peers}


def observe_many(handles, seconds=SECONDS, include_files=True, assist=False):
    # All observations share the same deadline. A missing reply for one hash
    # cannot delay the rest by another full observation period.
    deadline = time.monotonic() + seconds
    results = [{"status": "unknown", "reason": "timeout"} for _ in handles]
    remaining = set(range(len(handles)))
    metadata = {}
    while remaining and time.monotonic() < deadline:
        for index in tuple(remaining):
            handle = handles[index]
            status = handle.status()
            if status.total_payload_download:
                raise RuntimeError("Unexpected payload")
            if not status.has_metadata:
                continue
            if index not in metadata:
                info = handle.torrent_file()
                if info.priv():
                    handle.pause()
                    remaining.remove(index)
                    results[index] = {"status": "unknown", "reason": "private"}
                    continue
                metadata[index] = manifest(info) if include_files else {}
            if status.num_seeds > 0:
                results[index] = {"status": "seeder", "percent": 100, "seeds": status.num_seeds}
            elif status.num_peers:
                results[index] = coverage(handle.piece_availability())
            if results[index]["status"] in {"complete", "seeder"}:
                remaining.remove(index)
        if remaining:
            time.sleep(0.25)
    if assist and len(handles) == 1 and 0 in metadata:
        handle = handles[0]
        if handle.status().total_payload_download:
            raise RuntimeError("Unexpected payload")
        metadata[0] = helper_metadata(handle, handle.torrent_file())
    return [{**row, **metadata.get(i, {})} for i, row in enumerate(results)]


def observe(handle, seconds=SECONDS):
    return observe_many([handle], seconds, include_files=False)[0]


def main():
    assist = sys.argv[1:] == ["--assist"]
    batch = assist or sys.argv[1:] == ["--batch"]
    signal.alarm(SECONDS + 11)
    try:
        import libtorrent as lt

        signal.alarm(6)
        raw = sys.stdin.buffer.readline(1024).decode("ascii").removesuffix("\n")
        topics = json.loads(raw) if batch else [raw]
        if not valid_group(topics):
            raise ValueError("Invalid topics")
        signal.alarm(SECONDS + 8)
        items = [parameters(lt, topic) for topic in topics]
        session = tunnel_session(lt)
        handles = [session.add_torrent(item) for item in items]
        if assist:
            result = observe_many(handles, include_files=False, assist=True)
        else:
            result = observe_many(handles) if batch else observe(handles[0])
        session.pause()
    except (
        OSError,
        ValueError,
        RuntimeError,
        ImportError,
        TypeError,
        KeyError,
        AttributeError,
    ):
        result = {"status": "unknown", "reason": "unavailable"}
    # The controller receives one bounded response and removes the container.
    # Auto-removal and the alarm also cover a lost controller.
    print(json.dumps(result), flush=True)
    time.sleep(4)


if __name__ == "__main__":
    main()
