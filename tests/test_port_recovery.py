import base64
import json
import socket
import struct
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from docker.errors import NotFound

from mediavpn import port_recovery as ports
from mediavpn import port_worker as worker
from mediavpn.seedbox import Seedbox
from mediavpn.web_gateway import WebGateway

PROFILE = "a" * 24
IMAGE = "sha256:" + "f" * 64


class Containers:
    row = None

    def get(self, name):
        assert name == ports.NAME
        if not self.row:
            raise NotFound("missing")
        return self.row

    def run(self, image, **kwargs):
        assert self.row is None and image == IMAGE
        assert kwargs["read_only"] and kwargs["cap_drop"] == ["ALL"]
        assert kwargs["restart_policy"] == {"Name": "no"}
        # Docker's local driver enables compression by default and rejects a single file at start.
        assert kwargs["log_config"] == {
            "Type": "local",
            "Config": {"max-size": "1m", "max-file": "2"},
        }
        assert kwargs["command"][-2:] == [ports.WORKER, kwargs["labels"][ports.LEASE]]
        assert {v["bind"]: v["mode"] for v in kwargs["volumes"].values()} == {
            "/config": "ro",
            "/state": "rw",
        }
        assert "ports" not in kwargs and "devices" not in kwargs
        self.row = SimpleNamespace(
            labels=kwargs["labels"],
            name=kwargs["name"],
            stop=Mock(),
            remove=Mock(side_effect=self.remove),
            attrs={
                "Image": image,
                "State": {"Running": True},
                "HostConfig": {"NetworkMode": kwargs["network_mode"]},
            },
        )
        return self.row

    def remove(self, v, force):
        assert not v and not force
        self.row = None


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    docker = SimpleNamespace(containers=Containers())
    vpn = SimpleNamespace(
        id="b" * 64,
        reload=Mock(),
        labels={ports.OWNER: "mediavpn", ports.PROFILE: PROFILE},
        attrs={
            "State": {"Running": True, "StartedAt": "one"},
            "Config": {
                "Env": [
                    "FIREWALL=on",
                    "VPN_PORT_FORWARDING=on",
                    "VPN_PORT_FORWARDING_PROVIDER=protonvpn",
                ]
            },
        },
    )
    observed = {
        "healthy": True,
        "portPending": True,
        "publicIp": "8.8.8.8",
        "forwardedPort": None,
        "checkedAt": time.time(),
    }
    runtime = SimpleNamespace(
        enabled=True,
        host_data=tmp_path,
        docker=lambda: docker,
        status=lambda _: observed,
        container=lambda _: vpn,
        shared_profile=lambda: None,
    )
    web = SimpleNamespace(
        ensure_image=Mock(return_value=IMAGE),
        settings=lambda: {"enabled": False},
        generation=WebGateway.generation,
        torrent=lambda *_: None,
    )
    recovery = ports.TorrentPort(runtime, tmp_path, web, lambda p: p == PROFILE)
    monkeypatch.setattr(ports, "emit", Mock())
    return recovery, observed, vpn, docker.containers


def grant(scenario):
    recovery, observed, _, containers = scenario
    recovery.tick(PROFILE, observed)
    assert containers.row is None and recovery.next_attempt > time.monotonic() + 70
    recovery.next_attempt = 0
    recovery.tick(PROFILE, observed)
    row = containers.row
    assert row and not recovery.report(PROFILE, observed)
    cfg = ports.read(recovery.config)
    now = time.time()
    ports.write(
        recovery.status,
        {
            **cfg,
            "ready": True,
            "publicPort": 55001,
            "checkedAt": now,
            "expiresAt": now + 58,
        },
    )
    assert recovery.report(PROFILE, observed) == {
        "ready": True,
        "internalPort": cfg["internalPort"],
        "publicPort": 55001,
    }
    return row


@pytest.mark.parametrize(
    "reason",
    [
        "unverified",
        "ip",
        "shared",
        "web",
        "unhealthy",
        "no-forwarding",
        "disabled",
        "foreign",
        "stale",
        "assigned",
        "other-profile",
    ],
)
def test_never_attempt_without_dedicated_port_approval(scenario, reason):
    recovery, observed, vpn, containers = scenario
    if reason == "unverified":
        observed.pop("portPending")
    if reason == "ip":
        observed["publicIp"] = "192.168.10.1"
    if reason == "shared":
        recovery.runtime.shared_profile = lambda: PROFILE
    if reason == "web":
        recovery.gateway.settings = lambda: {"enabled": True}
    if reason == "unhealthy":
        observed["healthy"] = False
    if reason == "no-forwarding":
        vpn.attrs["Config"]["Env"].remove("VPN_PORT_FORWARDING=on")
    if reason == "disabled":
        recovery.allowed = lambda _: False
    if reason == "foreign":
        vpn.labels[ports.OWNER] = "other"
    if reason == "stale":
        observed["checkedAt"] -= 30
    if reason == "assigned":
        observed["forwardedPort"] = 50000
    if reason == "other-profile":
        vpn.labels[ports.PROFILE] = "c" * 24
    for _ in range(3):
        recovery.next_attempt = 0
        recovery.tick(PROFILE, observed)
    assert recovery.current is None and containers.row is None
    recovery.gateway.ensure_image.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        "namespace",
        "clock",
        "ip",
        "helper",
        "signature",
        "image",
        "expired",
        "stale",
        "unverified",
        "port",
        "config",
        "disabled",
        "wrong-profile",
    ],
)
def test_expired_or_mismatched_evidence_blocks_immediately(scenario, change):
    recovery, observed, vpn, _ = scenario
    row = grant(scenario)
    report = ports.read(recovery.status)
    if change == "namespace":
        vpn.attrs["State"]["StartedAt"] = "two"
    if change == "clock":
        report["checkedAt"] += 50
    if change == "ip":
        observed["publicIp"] = "8.8.4.4"
    if change == "helper":
        row.attrs["State"]["Running"] = False
    if change == "signature":
        row.labels[ports.SCRIPT] = "changed"
    if change == "image":
        row.attrs["Image"] = "unverified"
    if change == "expired":
        report["expiresAt"] = time.time() + 6
    if change == "stale":
        report["checkedAt"] -= 15
    if change == "unverified":
        observed.pop("portPending")
    if change == "port":
        report["publicPort"] = 0
    if change == "config":
        report["identity"] = "d" * 32
    if change == "disabled":
        recovery.allowed = lambda _: False
    if change == "wrong-profile":
        row.labels[ports.PROFILE] = "c" * 24
    ports.write(recovery.status, report)
    assert recovery.report(PROFILE, observed) is None
    row.stop.assert_not_called()


def test_fresh_restart_preserves_helper_and_normal_port_retires_only_owned_mapping(
    scenario,
):
    recovery, observed, vpn, containers = scenario
    row = grant(scenario)
    after = ports.TorrentPort(
        recovery.runtime, recovery.directory.parent, recovery.gateway, recovery.allowed
    )
    assert after.report(PROFILE, observed) is None
    after.tick(PROFILE, observed)
    assert (
        after.report(PROFILE, observed)["publicPort"] == 55001 and containers.row is row
    )
    observed.update(forwardedPort=41020, portPending=False)
    after.tick(PROFILE, observed)
    assert containers.row is None and after.report(PROFILE, observed) is None
    assert not after.config.exists() and not after.status.exists()
    assert vpn.attrs["State"]["Running"]
    row.stop.assert_called_once()
    row.remove.assert_called_once_with(v=False, force=False)


def test_docker_name_collision_does_not_stop_foreign_container(scenario):
    recovery, _, _, _ = scenario
    row = grant(scenario)
    row.labels[ports.OWNER] = "foreign"
    with pytest.raises(ValueError):
        recovery.stop()
    row.stop.assert_not_called()
    row.remove.assert_not_called()


def test_change_while_preparing_the_lease_stops_before_starting_it(scenario):
    recovery, observed, vpn, containers = scenario
    recovery.tick(PROFILE, observed)
    recovery.next_attempt = 0

    def changed():
        vpn.attrs["State"]["StartedAt"] = "two"
        return IMAGE

    recovery.gateway.ensure_image = changed
    recovery.tick(PROFILE, observed)
    assert not recovery.config.exists() and containers.row is None


def test_binding_and_announcement_checked_before_rpc(scenario, tmp_path, monkeypatch):
    recovery, observed, vpn, _ = scenario
    grant(scenario)
    seed = Seedbox(recovery.runtime, tmp_path)
    seed.port_recovery = recovery
    seed.web_gateway = recovery.gateway
    monkeypatch.setattr(
        seed, "settings", lambda: {"profileId": PROFILE, "enabled": True}
    )
    generation = seed.generation(vpn, seed.observed(PROFILE))
    child = SimpleNamespace(
        labels={ports.GENERATION: generation},
        reload=Mock(),
        attrs={
            "State": {"Running": True},
            "HostConfig": {"NetworkMode": "container:" + vpn.id},
        },
    )
    monkeypatch.setattr(seed, "child", lambda: child)
    cfg = ports.read(recovery.config)
    prefs = {
        "current_network_interface": "tun0",
        "listen_port": cfg["internalPort"],
        "announce_port": 55001,
        "upnp": False,
    }
    monkeypatch.setattr(
        seed,
        "execute",
        lambda *_: {"body": base64.b64encode(json.dumps(prefs).encode()).decode()},
    )
    assert seed.status()["ready"] and seed.status()["dedicatedPort"]
    for key, bad in [
        ("announce_port", 50001),
        ("listen_port", 8080),
        ("upnp", True),
        ("current_network_interface", "eth0"),
    ]:
        original = prefs[key]
        prefs[key] = bad
        assert not seed.status()["ready"]
        prefs[key] = original
    observed["healthy"] = False
    assert not seed.status()["downloadsEnabled"]


def test_address_and_mapping_must_match(monkeypatch):
    monkeypatch.setattr(
        worker,
        "exchange",
        lambda _: struct.pack("!BBHI4s", 0, 128, 0, 10, socket.inet_aton("192.0.2.1")),
    )
    worker.verify_address("192.0.2.1")
    with pytest.raises(ValueError):
        worker.verify_address("192.0.2.2")
    for args in [(0, 1, 0, 0, 0), (41230, 1, 41231, 1, 0), (41230, 1, 41230, 0, 0)]:
        with pytest.raises(ValueError):
            worker.mapping(None, *args, set())


def test_no_packet_when_gateway_route_is_not_tun0(monkeypatch):
    monkeypatch.setattr(
        worker.subprocess, "check_output", lambda *a, **k: b'[{"dev":"eth0"}]'
    )
    sock = Mock()
    monkeypatch.setattr(worker.socket, "socket", sock)
    with pytest.raises(ValueError):
        worker.verify_address("192.0.2.3")
    sock.assert_not_called()
