"""Restore the dedicated MediaSeed lease when Gluetun keeps reporting port zero."""

import hashlib
import ipaddress
import json
import os
import re
import secrets
import tempfile
import time
from pathlib import Path

from docker.errors import NotFound

from .diagnostics import emit

NAME = "mediavpn-seed-port"
OWNER = "org.mediahub.mediavpn.owner"
ROLE = "org.mediahub.mediavpn.helper"
PROFILE = "org.mediahub.mediavpn.profile"
GENERATION = "org.mediahub.mediavpn.generation"
LEASE = "org.mediahub.mediavpn.lease"
SCRIPT = "org.mediahub.mediavpn.lease-source"
GRACE = 75  # Allow the original 60-second lease to expire before trying a separate one.
WORKER = Path(__file__).with_name("port_worker.py").read_text(encoding="utf-8")
FINGERPRINT = hashlib.sha256(WORKER.encode()).hexdigest()


def read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2048:
        return {}
    try:
        value = json.loads(path.read_bytes())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def write(path, value):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


class TorrentPort:
    """Only tick and stop may change state. Called under Seedbox.lock."""

    def __init__(self, runtime, directory, gateway, allowed):
        self.runtime, self.gateway, self.allowed = runtime, gateway, allowed
        self.directory = Path(directory) / "seed-port"
        for path in (
            self.directory,
            self.directory / "config",
            self.directory / "state",
        ):
            path.mkdir(mode=0o700, exist_ok=True)
            if (
                path.is_symlink()
                or not path.is_dir()
                or path.stat().st_uid != os.geteuid()
            ):
                raise ValueError("Check MediaSeed port directory ownership")
            path.chmod(0o700)
        self.config = self.directory / "config/settings.json"
        self.status = self.directory / "state/status.json"
        self.current = None
        self.verified_image = None
        self.next_attempt = 0
        self.checked = False

    def helper(self):
        try:
            row = self.runtime.docker().containers.get(NAME)
        except NotFound:
            return None
        if (
            row.name != NAME
            or row.labels.get(OWNER) != "mediavpn"
            or row.labels.get(ROLE) != "seed-port"
            or not re.fullmatch(r"[a-f0-9]{32}", row.labels.get(LEASE, ""))
            or not re.fullmatch(r"[a-f0-9]{24}", row.labels.get(PROFILE, ""))
        ):
            raise ValueError("Unexpected owner of MediaSeed port helper")
        return row

    def context(self, profile, observed):
        if (
            observed.get("healthy") is not True
            or observed.get("portPending") is not True
            or observed.get("forwardedPort") is not None
            or not 0 <= time.time() - observed.get("checkedAt", 0) < 15
            or not self.allowed(profile)
            or self.runtime.shared_profile() == profile
            or self.gateway.settings().get("enabled")
        ):
            return None
        address = ipaddress.IPv4Address(observed.get("publicIp"))
        if not address.is_global:
            return None
        vpn = self.runtime.container(profile)
        if not vpn:
            return None
        vpn.reload()
        flags = vpn.attrs["Config"]["Env"]
        if (
            not vpn.attrs["State"]["Running"]
            or vpn.labels.get(OWNER) != "mediavpn"
            or vpn.labels.get(PROFILE) != profile
            or vpn.labels.get(ROLE)
            or vpn.labels.get("org.mediahub.mediavpn.shared")
            or vpn.labels.get("org.mediahub.mediavpn.web-targets")
            or "FIREWALL=on" not in flags
            or "VPN_PORT_FORWARDING=on" not in flags
            or "VPN_PORT_FORWARDING_PROVIDER=protonvpn" not in flags
        ):
            return None
        return profile, self.gateway.generation(vpn), str(address)

    @staticmethod
    def matches(row, config, context):
        profile, generation, address = context
        return (
            row is not None
            and row.attrs["State"]["Running"] is True
            and row.labels.get(PROFILE) == profile
            and row.labels.get(GENERATION) == generation
            and row.labels.get(SCRIPT) == FINGERPRINT
            and row.attrs["HostConfig"]["NetworkMode"]
            == "container:" + generation.split(":")[0]
            and config.get("enabled") is True
            and config.get("identity") == row.labels.get(LEASE)
            and config.get("generation") == generation
            and config.get("publicIp") == address
            and type(config.get("internalPort")) is int
            and 35000 <= config["internalPort"] < 49000
        )

    def report(self, profile, observed):
        """Read a current, independently verified mapping. Never create or restart a helper here."""
        if not observed.get("portPending"):
            return None
        try:
            cfg = read(self.config)
            result = read(self.status)
            now = time.time()
            if (
                not cfg.get("enabled")
                or result.get("ready") is not True
                or not 0 <= now - cfg["checkedAt"] < 25
                or not 0 <= now - result["checkedAt"] < 12
                or not 10 < result["expiresAt"] - now <= 61
                or type(result["publicPort"]) is not int
                or not 1024 <= result["publicPort"] <= 65535
                or any(
                    result[k] != cfg[k]
                    for k in ("internalPort", "identity", "generation", "publicIp")
                )
            ):
                return None
            context = self.context(profile, observed)
            row = self.helper()
            if (
                context
                and self.verified_image
                and self.matches(row, cfg, context)
                and row.attrs["Image"] == self.verified_image
            ):
                return {
                    "ready": True,
                    "internalPort": cfg["internalPort"],
                    "publicPort": result["publicPort"],
                }
        except (ValueError, KeyError, OSError, TypeError):
            return None
        return None

    def stop(self):
        self.current = None
        if self.checked and not self.config.exists():
            return
        row = self.helper()
        if row:
            write(self.config, {"enabled": False})
            row.stop(timeout=18)
            row.remove(v=False, force=False)
        self.config.unlink(missing_ok=True)
        self.status.unlink(missing_ok=True)
        self.checked = True

    def tick(self, profile, observed):
        context = self.context(profile, observed)
        if not context:
            self.stop()
            return
        now = time.monotonic()
        if self.current != context:
            self.next_attempt = now + GRACE
            self.current = context
        row, saved = self.helper(), read(self.config)
        if (
            row
            and self.matches(row, saved, context)
            and 0 <= time.time() - saved.get("checkedAt", 0) < 25
        ):
            expected = self.verified_image or self.gateway.ensure_image()
            if row.attrs["Image"] == expected and re.fullmatch(
                r"sha256:[a-f0-9]{64}", expected
            ):
                self.verified_image = expected
                write(self.config, {**saved, "checkedAt": time.time()})
                return
        if row:
            self.stop()
            self.current = context
            self.next_attempt = max(self.next_attempt, now + 30)
        if now < self.next_attempt:
            return
        self.next_attempt = now + 60
        image = self.gateway.ensure_image()
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
            raise ValueError("Unverified gateway image")
        # Image preparation can take time. Repeat the provider inspection afterwards.
        if self.context(profile, self.runtime.status(profile)) != context:
            self.stop()
            return
        _, generation, address = context
        self.verified_image = image
        identity = secrets.token_hex(16)
        volume = self.runtime.host_data / "seed-port"
        self.status.unlink(missing_ok=True)
        write(
            self.config,
            {
                "enabled": True,
                "identity": identity,
                "generation": generation,
                "publicIp": address,
                "checkedAt": time.time(),
                "internalPort": 35000 + secrets.randbelow(14000),
            },
        )
        self.runtime.docker().containers.run(
            image,
            name=NAME,
            detach=True,
            network_mode="container:" + generation.split(":")[0],
            entrypoint=["python3"],
            command=["-I", "-B", "-c", WORKER, identity],
            labels={
                OWNER: "mediavpn",
                ROLE: "seed-port",
                PROFILE: profile,
                GENERATION: generation,
                LEASE: identity,
                SCRIPT: FINGERPRINT,
            },
            volumes={
                str(volume / "config"): {"bind": "/config", "mode": "ro"},
                str(volume / "state"): {"bind": "/state", "mode": "rw"},
            },
            cap_drop=["ALL"],
            cap_add=["NET_ADMIN"],
            read_only=True,
            tmpfs={"/run": "rw,noexec,nosuid,nodev,size=1m"},
            security_opt=["no-new-privileges:true"],
            restart_policy={"Name": "no"},
            pids_limit=24,
            mem_limit="64m",
            log_config={"Type": "local", "Config": {"max-size": "1m", "max-file": "2"}},
        )
        emit(
            self.runtime,
            "torrent.port_requested",
            reason="provider_port_zero",
            profile=profile,
        )
        return True  # A new worker can report its first lease before the normal tick.
