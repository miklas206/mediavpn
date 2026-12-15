"""Simulated provider control plus an isolated loopback metadata exchange."""

import base64
import io
import json
import tarfile
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from mediavpn import availability, peer_measurement
from mediavpn.search import validate
from mediavpn.seedbox import Seedbox

TOPIC = "a" * 40
PROFILE = "b" * 24
IMAGE = "sha256:" + "1" * 64


def encoded(value):
    return {
        "status": 200,
        "body": base64.b64encode(json.dumps(value).encode()).decode(),
    }


def call(box, identifier=TOPIC):
    result = box.rpc("search/probe", "POST", {"hash": identifier})
    return json.loads(base64.b64decode(result["body"]))


@pytest.fixture
def provider(tmp_path, monkeypatch):
    docker = Mock()
    vpn = SimpleNamespace(
        id="d" * 64, reload=Mock(), attrs={"State": {"StartedAt": "a"}}
    )
    runtime = SimpleNamespace(docker=lambda: docker, container=lambda _: vpn)
    docker.containers.get.return_value = SimpleNamespace(
        id="e" * 64, attrs={"Image": IMAGE}
    )
    monkeypatch.setattr(availability.socket, "gethostname", lambda: "e" * 12)
    helper = docker.containers.run.return_value
    helper.logs.return_value = b'{"status":"partial","percent":64,"private":"internal"}'
    helper.put_archive.return_value = True
    box = Seedbox(runtime, tmp_path)
    box.status = Mock(return_value={"ready": True, "profileId": PROFILE})
    box.execute = Mock(return_value=encoded([]))
    box.child = Mock(return_value=object())
    return box, docker, helper, vpn


def test_limited_integration_only_accepts_one_public_identifier():
    validate("search/probe", "POST", {"hash": TOPIC})
    validate("search/probe", "POST", {"hash": "c" * 64})
    for method, body in [
        ("GET", {"hash": TOPIC}),
        ("POST", {"hash": TOPIC, "url": "https://example.org"}),
        ("POST", {"hash": "0" * 40}),
        ("POST", {"hash": False}),
        ("POST", {"hash": "xx"}),
        ("POST", {"hash": "magnet:?xt=urn:btih:" + TOPIC}),
    ]:
        with pytest.raises(HTTPException):
            validate("search/probe", method, body)


def test_tunnel_private_tmp_and_bounded_result(provider):
    box, docker, helper, vpn = provider
    measured = call(box)
    assert measured["status"] == "partial" and measured["percent"] == 64
    assert 0 < measured["checkedAt"] <= time.time() and measured["durationMs"] >= 0
    assert set(measured) == {"status", "percent", "checkedAt", "durationMs"}
    assert box.execute.call_args.args[1:] == ("torrents/info", "GET", {"hashes": TOPIC})
    create = docker.containers.run.call_args
    assert (
        create.args == (IMAGE,)
        and create.kwargs["network_mode"] == "container:" + vpn.id
    )
    assert create.kwargs["read_only"] and create.kwargs["auto_remove"]
    assert create.kwargs["cap_drop"] == ["ALL"] and create.kwargs["user"] == "1000:1000"
    assert "volumes" not in create.kwargs and "environment" not in create.kwargs
    assert TOPIC not in str(create)
    folder, content = helper.put_archive.call_args.args
    assert folder == "/tmp"
    with tarfile.open(fileobj=io.BytesIO(content)) as archive:
        assert archive.getnames() == ["observation"]
        entry = archive.next() or archive.getmember("observation")
        assert (
            entry.mode == 0o400 and archive.extractfile(entry).read().decode() == TOPIC
        )
    helper.kill.assert_called_once()


def test_vpn_loss_rejects_sample_and_cleans_up(provider):
    box, _, helper, vpn = provider

    def changed(**kwargs):
        vpn.attrs["State"]["StartedAt"] = "different"
        return b'{"status":"complete","percent":100}'

    helper.logs.side_effect = changed
    with pytest.raises(HTTPException) as error:
        call(box)
    assert error.value.status_code == 409
    helper.kill.assert_called_once()
    box.status.return_value["ready"] = False
    with pytest.raises(HTTPException):
        call(box)
    assert helper.logs.call_count == 1


def test_bad_delivery_and_another_concurrent_check_never_touch_client(provider):
    box, docker, helper, _ = provider
    with box.probe_slot:
        assert call(box)["reason"] == "busy"
    docker.containers.run.assert_not_called()
    helper.put_archive.return_value = False
    assert call(box)["reason"] == "unavailable"
    helper.kill.assert_called_once()
    helper.put_archive.return_value = True
    helper.logs.return_value = b"not JSON"
    assert call(box)["status"] == "unknown"
    assert helper.kill.call_count == 2


def test_read_verified_client_and_reject_unrelated_rows(provider):
    box, docker, _, _ = provider
    box.execute.return_value = encoded(
        [{"hash": "d" * 40, "num_seeds": 12}, {"hash": TOPIC, "num_seeds": 2}]
    )
    result = call(box)
    assert (
        result["status"] == "seeder"
        and result["seeds"] == 2
        and result["percent"] == 100
    )
    docker.containers.run.assert_not_called()
    box.execute.return_value = encoded(
        [{"hash": TOPIC, "availability": 0.99999, "num_leechs": 2}]
    )
    assert call(box)["percent"] == 99
    box.execute.return_value = encoded(
        [{"hash": TOPIC, "availability": 1.2, "num_leechs": 2}]
    )
    assert call(box)["status"] == "complete"
    docker.containers.run.assert_not_called()


def test_unique_piece_coverage_and_timeouts():
    assert peer_measurement.coverage([3, 5, 0]) == {"status": "partial", "percent": 66}
    assert peer_measurement.coverage([])["status"] == "unknown"
    assert peer_measurement.coverage([1, 1])["status"] == "complete"
    assert peer_measurement.observe(None, seconds=0) == {
        "status": "unknown",
        "reason": "timeout",
    }
    assert (
        availability.observation({"status": "partial", "percent": 100})["status"]
        == "unknown"
    )
    assert (
        availability.observation({"status": "seeder", "seeds": 0})["status"]
        == "unknown"
    )


def test_tunnel_binding_no_fallback(monkeypatch):
    fake = Mock()
    fake.session.return_value.get_settings.return_value = {
        "listen_interfaces": "tun0:0",
        "outgoing_interfaces": "tun0",
    }
    monkeypatch.setattr(
        peer_measurement.socket,
        "if_nametoindex",
        lambda name: 1 if name == "tun0" else (_ for _ in ()).throw(AssertionError()),
    )
    peer_measurement.tunnel_session(fake)
    settings = fake.session.call_args.args[0]
    assert (
        settings["listen_interfaces"] == "tun0:0"
        and settings["outgoing_interfaces"] == "tun0"
    )
    assert all(
        not settings[k]
        for k in (
            "enable_dht",
            "enable_lsd",
            "enable_natpmp",
            "enable_upnp",
            "listen_system_port_fallback",
        )
    )
    fake.session.return_value.apply_settings.assert_called_once_with(
        {"enable_dht": True}
    )
    fake.session.return_value.get_settings.return_value["outgoing_interfaces"] = "eth0"
    with pytest.raises(RuntimeError):
        peer_measurement.tunnel_session(fake)


def test_actual_session_reads_only_metadata_from_synthetic_loopback(tmp_path):
    lt = pytest.importorskip("libtorrent")
    source = tmp_path / "source"
    target = tmp_path / "measurement"
    source.mkdir()
    target.mkdir()
    file = source / "synthetic.bin"
    file.write_bytes(bytes(range(256)) * 256)
    # Construct deterministic v1 metadata for our own four pieces.
    import hashlib

    payload = file.read_bytes()
    pieces = b"".join(
        hashlib.sha1(payload[i : i + 16384], usedforsecurity=False).digest()
        for i in range(0, len(payload), 16384)
    )
    data = lt.torrent_info(
        {
            b"info": {
                b"name": file.name.encode(),
                b"length": len(payload),
                b"piece length": 16384,
                b"pieces": pieces,
            }
        }
    )
    cfg = {
        "listen_interfaces": "lo:0",
        "outgoing_interfaces": "lo",
        "enable_dht": False,
        "enable_lsd": False,
        "enable_natpmp": False,
        "enable_upnp": False,
        "allow_multiple_connections_per_ip": True,
        "close_redundant_connections": False,
    }
    seed = lt.session(cfg)
    observer = lt.session(cfg)
    original = lt.add_torrent_params()
    original.ti = data
    original.save_path = str(source)
    seed.add_torrent(original)
    params = peer_measurement.parameters(lt, str(data.info_hash()))
    assert not params.trackers and not params.url_seeds and not params.http_seeds
    params.save_path = str(target)
    handle = observer.add_torrent(params)
    deadline = time.monotonic() + 3
    while not seed.listen_port() and time.monotonic() < deadline:
        time.sleep(0.05)
    handle.connect_peer(("127.0.0.1", seed.listen_port()))
    result = peer_measurement.observe(handle, seconds=5)
    assert result["status"] == "seeder" and result["percent"] == 100
    assert handle.status().total_payload_download == 0 and not list(target.iterdir())
