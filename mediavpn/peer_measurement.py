"""One disposable, metadata-only observation in the verified tunnel namespace."""

import json
import re
import signal
import socket
import time
from pathlib import Path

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


def observe(handle, seconds=SECONDS):
    deadline = time.monotonic() + seconds
    result = {"status": "unknown", "reason": "timeout"}
    while time.monotonic() < deadline:
        status = handle.status()
        if status.total_payload_download:
            raise RuntimeError("Unexpected payload")
        if status.has_metadata:
            if status.num_seeds > 0:
                return {"status": "seeder", "percent": 100, "seeds": status.num_seeds}
            if status.num_peers:
                result = coverage(handle.piece_availability())
                if result["status"] == "complete":
                    return result
        time.sleep(0.25)
    return result


def main():
    signal.alarm(SECONDS + 11)
    try:
        import libtorrent as lt

        target = Path("/tmp/observation")
        deadline = time.monotonic() + 5
        while not target.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        topic = target.read_text("ascii")
        target.unlink()
        item = parameters(lt, topic)
        session = tunnel_session(lt)
        result = observe(session.add_torrent(item))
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
    # The controller polls the single public line and removes this container.
    # Auto-removal and the alarm also cover a lost controller.
    print(json.dumps(result), flush=True)
    time.sleep(4)


if __name__ == "__main__":
    main()
