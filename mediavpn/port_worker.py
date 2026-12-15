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


class MissingReply(TimeoutError):
    """The gateway did not answer a request sent on the verified tunnel."""


class PortServiceRefused(ConnectionRefusedError):
    """The UDP service refused a datagram, without a NAT-PMP grant or denial."""


class RetryDelay:
    """Back off after closing access. Never retain a rejected lease here."""

    def __init__(self):
        self.fast = iter(())
        self.backoff = 0

    def after_failure(self, error, previously_confirmed):
        if isinstance(error, PortServiceRefused):
            # Only a recently working port qualifies for a short recheck.
            # First setup, explicit NAT-PMP errors and persistent failures
            # use the normal backoff. Each attempt starts with a blank lease.
            if previously_confirmed:
                self.fast = iter((0.25, 0.5, 1.0))
            delay = next(self.fast, None)
            if delay is not None:
                return delay
        self.fast = iter(())
        self.backoff = min(self.backoff + 6, 18)
        return self.backoff


RESERVE = 10  # Keep the same safety margin enforced by TorrentPort.report.
FORBIDDEN = frozenset({8080, 8000, 51820, 51879})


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
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"tun0")
        sock.connect((gateway, 5351))
        # NAT-PMP requests are idempotent. Only repeat a lost reply. Bound
        # each exchange to less than the previous two-second timeout.
        for timeout in (0.25, 0.5, 1.0):
            sock.settimeout(timeout)
            try:
                sock.send(packet)
                try:
                    return sock.recv(64)
                except TimeoutError:
                    continue
            except ConnectionRefusedError as exc:
                raise PortServiceRefused("NAT-PMP service unavailable") from exc
        raise MissingReply("No NAT-PMP reply on tun0")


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


class Lease:
    """One verified TCP/UDP pair. No failed attempt can extend either deadline."""

    def __init__(self):
        self.public = 0
        self.deadline = self.expires_at = self.due = 0
        self.retrying = False

    def remaining(self):
        return min(self.deadline - time.monotonic(), self.expires_at - time.time())

    def refresh(self, nat, inside, address, request):
        start, wall = time.monotonic(), time.time()
        if self.public and self.remaining() <= RESERVE:
            raise ValueError("Lease is expiring")
        try:
            verify_address(address)
            if self.public:
                # The initial allocator rolls back both mappings on a partial
                # grant. Never send that deletion for a lost renewal response.
                lifetime = 60
                for opcode in (2, 1):
                    result = request(opcode, inside, self.public, 60, FORBIDDEN)
                    if result["publicPort"] != self.public:
                        raise ValueError("Provider changed the confirmed port")
                    lifetime = min(lifetime, result["lifetime"])
                public = self.public
            else:
                pair = nat.lease(inside, 0, FORBIDDEN, exchange=request)
                public, lifetime = pair["publicPort"], min(60, pair["lifetime"])
        except MissingReply:
            if not self.public or self.remaining() <= RESERVE:
                raise
            self.retrying = True
            self.due = time.monotonic() + 2
            return
        if not 1024 <= public <= 65535 or public in FORBIDDEN or lifetime < 30:
            raise ValueError("Invalid public mapping")
        self.public = public
        self.deadline = start + lifetime
        self.expires_at = wall + lifetime
        self.due = start + min(28, lifetime / 2)
        self.retrying = False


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

    def inactive(reason="stopped"):
        try:
            write(status, {"ready": False, "checkedAt": time.time(), "reason": reason})
        finally:
            permit(nat, inside, identity, False)

    pair = Lease()
    last_public = 0
    retry = RetryDelay()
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
                if time.monotonic() >= pair.due:
                    pair.refresh(nat, inside, value["publicIp"], request)
                    last_public = pair.public
                if pair.remaining() <= RESERVE:
                    raise ValueError("Lease is expiring")
                permit(nat, inside, identity, True)
                # The controller may have disabled this lease while waiting
                # for replies. Re-read its heartbeat before reporting ready.
                current = json.loads(config.read_text())
                validate(current, identity, time.time())
                if stop.is_set() or any(
                    current[k] != value[k]
                    for k in ("internalPort", "publicIp", "generation")
                ):
                    break
                remaining = pair.remaining()
                if remaining <= RESERVE:
                    raise ValueError("Lease is expiring")
                write(
                    status,
                    {
                        **value,
                        "ready": True,
                        "retrying": pair.retrying,
                        "checkedAt": time.time(),
                        "publicPort": pair.public,
                        "expiresAt": min(pair.expires_at, time.time() + remaining),
                    },
                )
                retry = RetryDelay()
                stop.wait(
                    max(0.05, min(3, pair.due - time.monotonic(), remaining - RESERVE))
                )
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                struct.error,
                subprocess.SubprocessError,
            ) as error:
                inactive(type(error).__name__)
                delay = retry.after_failure(error, bool(pair.public))
                pair = Lease()
                stop.wait(delay)
    finally:
        inactive()
        if last_public:
            for opcode in (1, 2):
                try:
                    request(opcode, inside, last_public, 0, set())
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass


if __name__ == "__main__":
    main()
