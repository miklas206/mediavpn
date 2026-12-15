"""Fixed entry point run by the approved gateway image for a dedicated MediaSeed lease."""

import json
import re
import signal
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path


def validate(config, identity, now):
    if (
        config.get("identity") != identity
        or not re.fullmatch(r"[a-f0-9]{32}", identity)
        or config.get("enabled") is not True
        or not 0 <= now - config["checkedAt"] < 25
        or type(config["internalPort"]) is not int
        or not 35000 <= config["internalPort"] < 49000
    ):
        raise ValueError("Expired MediaSeed port request")


def exchange(packet):
    # No hostname lookup and no fallback to another interface, even if a route
    # changes between the lookup and the send.
    gateway = "10.2.0.1"
    route = json.loads(
        subprocess.check_output(["ip", "-4", "-j", "route", "get", gateway], timeout=3)
    )
    if len(route) != 1 or route[0].get("dev") != "tun0":
        raise ValueError("No provider route")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(2)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"tun0")
        sock.connect((gateway, 5351))
        sock.send(packet)
        return sock.recv(64)


def verify_address(expected):
    version, op, result, _, address = struct.unpack("!BBHI4s", exchange(b"\0\0"))
    if (version, op, result) != (0, 128, 0) or socket.inet_ntoa(address) != expected:
        raise ValueError("Provider address changed")


def mapping(nat, inside, opcode, private, public, lifetime, forbidden):
    if private != inside or not 35000 <= inside < 49000 or opcode not in (1, 2):
        raise ValueError("Unexpected local port")
    if lifetime not in (0, 60) or (not lifetime and not public):
        raise ValueError("Unexpected lease")
    packet = struct.pack("!BBHHHI", 0, opcode, 0, private, public, lifetime)
    return nat.mapping(
        exchange(packet), opcode, private, forbidden, deleting=not lifetime
    )


def check_unused(inside):
    with socket.socket() as tcp, socket.socket(type=socket.SOCK_DGRAM) as udp:
        tcp.bind(("0.0.0.0", inside))
        udp.bind(("0.0.0.0", inside))


def permit(nat, inside, identity, allow):
    # Only the two exact MediaSeed rules owned by this lease. No table flush,
    # route, forwarding-policy, WireGuard or Gluetun configuration change.
    for protocol in ("tcp", "udp"):
        rule = (
            "INPUT",
            "-i",
            "tun0",
            "-p",
            protocol,
            "--dport",
            str(inside),
            "-m",
            "comment",
            "--comment",
            "mh-seed-" + identity,
            "-j",
            "ACCEPT",
        )
        exists = nat.iptables("-C", *rule, check=False).returncode
        if exists not in (0, 1):
            raise ValueError("Cannot verify client port")
        if allow and exists:
            nat.iptables("-I", *rule)
        if not allow and not exists:
            nat.iptables("-D", *rule)
        if allow:
            nat.iptables("-C", *rule)


def main():
    import sys

    sys.path.insert(0, "/opt/gateway")
    import natpmp as nat
    from observer import write

    identity = sys.argv[1]
    config = Path("/config/settings.json")
    status = Path("/state/status.json")
    value = json.loads(config.read_text())
    validate(value, identity, time.time())
    inside = value["internalPort"]
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    def request(*args):
        return mapping(nat, inside, *args)

    def inactive():
        try:
            write(status, {"ready": False, "checkedAt": time.time()})
        finally:
            permit(nat, inside, identity, False)

    prior = 0
    due = 0
    deadline = 0
    failures = 0
    try:
        # A new worker must never adopt an unrelated listening socket.
        check_unused(inside)
        while not stop.is_set():
            try:
                state = json.loads(config.read_text())
                validate(state, identity, time.time())
            except (OSError, ValueError, TypeError, KeyError):
                break
            if any(
                state[k] != value[k] for k in ("internalPort", "publicIp", "generation")
            ):
                break
            try:
                if time.monotonic() >= due:
                    verify_address(value["publicIp"])
                    start = time.monotonic()
                    lease = nat.lease(
                        inside, prior, {8080, 8000, 51820, 51879}, exchange=request
                    )
                    prior = lease["publicPort"]
                    deadline = start + min(60, lease["lifetime"])
                    due = start + min(28, lease["lifetime"] // 2)
                    if prior < 1024:
                        raise ValueError("Refusing reserved port")
                permit(nat, inside, identity, True)
                validate(state, identity, time.time())
                remaining = deadline - time.monotonic()
                if remaining <= 10:
                    raise ValueError("Lease is expiring")
                write(
                    status,
                    {
                        **value,
                        "ready": True,
                        "checkedAt": time.time(),
                        "publicPort": prior,
                        "expiresAt": time.time() + remaining,
                    },
                )
                failures = 0
                stop.wait(3)
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                struct.error,
                subprocess.SubprocessError,
            ):
                inactive()
                due = 0
                failures = min(failures + 1, 3)
                stop.wait(min(6 * failures, 18))
    finally:
        inactive()
        if prior:
            for opcode in (1, 2):
                try:
                    request(opcode, inside, prior, 0, set())
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass


if __name__ == "__main__":
    main()
