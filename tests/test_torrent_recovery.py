"""Provider restart, preparation races and preservation of application-owned queue data."""

import base64
import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from docker.errors import APIError, NotFound

from mediavpn.seedbox import Seedbox


@pytest.mark.parametrize(
    "switch", ["stopped", "changed", "generation", "network", "port", "profile"]
)
def test_restart_requires_current_provider_and_network(tmp_path, switch):
    selected = "a" * 24
    count = []
    queue = tmp_path / "synthetic.fastresume"
    queue.write_bytes(b"synthetic-paused")
    provider = SimpleNamespace(
        id="old", reload=lambda: None, attrs={"State": {"StartedAt": "1"}}
    )
    observation = {"healthy": False, "forwardedPort": None, "publicIp": None}
    runtime = SimpleNamespace(
        enabled=True,
        status=lambda key: dict(observation),
        container=lambda key: provider,
    )
    seed = Seedbox(runtime, tmp_path)
    seed.path.write_text(json.dumps({"profileId": selected, "enabled": True}))
    current = []
    seed.child = lambda: current[0] if current else None

    def create(vpn, generation, port):
        def remove(**kwargs):
            assert not kwargs["v"] and not kwargs["force"]
            current.clear()

        def start():
            assert observation["healthy"] and observation["forwardedPort"] == port
            assert seed.settings()["profileId"] == selected
            count.append("started")
            child.attrs["State"]["Running"] = True

        child = SimpleNamespace(
            labels={"org.mediahub.mediavpn.generation": generation},
            attrs={
                "State": {"Running": False},
                "HostConfig": {"NetworkMode": "container:" + vpn.id},
            },
            start=start,
            reload=lambda: None,
            remove=remove,
            stop=lambda **kwargs: child.attrs["State"].update(Running=False),
        )
        current.append(child)

    create(provider, "old:1", 54321)
    current[0].attrs["State"]["Running"] = True
    seed.status_snapshot = (time.monotonic(), {"ready": True})
    seed.read_cache["stale"] = object()
    seed.reconcile()
    assert not seed.startup_pending and "stoppet" in seed.error
    assert not count and not current[0].attrs["State"]["Running"]
    assert seed.status_snapshot is None and not seed.read_cache
    provider.id = "new"
    observation.update(healthy=True, forwardedPort=54321)

    def interrupted(vpn, generation, port):
        create(vpn, generation, port)
        if switch == "stopped":
            observation["healthy"] = False
        if switch == "changed":
            provider.id = "replacement"
        if switch == "generation":
            provider.attrs["State"]["StartedAt"] = "2"
        if switch == "network":
            current[0].attrs["HostConfig"]["NetworkMode"] = "bridge"
        if switch == "port":
            observation["forwardedPort"] = None
        if switch == "profile":
            seed.path.write_text(json.dumps({"profileId": "b" * 24, "enabled": True}))

    seed.create = interrupted
    seed.reconcile()
    assert not count
    assert not seed.status()["ready"]
    seed.path.write_text(json.dumps({"profileId": selected, "enabled": True}))
    observation.update(healthy=True, forwardedPort=54321)
    seed.create = create
    prefs = {}

    def execute(child, path, method, payload):
        assert path in {"app/preferences", "app/setPreferences"}
        if method == "POST":
            prefs.update(json.loads(payload["json"]))
        return {"body": base64.b64encode(json.dumps(prefs).encode()).decode()}

    seed.execute = execute
    seed.reconcile()
    assert seed.startup_pending
    assert not seed.status()["ready"]
    seed.reconcile()
    assert not seed.startup_pending
    assert (
        count == ["started"]
        and seed.status()["ready"]
        and prefs["current_network_interface"] == "tun0"
    )
    assert queue.read_bytes() == b"synthetic-paused"
    current[0].attrs["HostConfig"]["NetworkMode"] = "bridge"
    assert not seed.status()["ready"]


def test_only_confirmed_missing_child_is_ignored(tmp_path):
    seed = Seedbox(SimpleNamespace(enabled=True), tmp_path)
    child = SimpleNamespace(reload=Mock(side_effect=NotFound("gone")))
    seed.child = lambda: None
    seed.retire(child, True)
    seed.child = lambda: child
    with pytest.raises(NotFound):
        seed.retire(child, True)
    child.reload.side_effect = APIError("daemon unavailable")
    seed.child = lambda: None
    with pytest.raises(APIError):
        seed.retire(child, True)


@pytest.mark.parametrize("selection", ["downloading", "all"])
def test_update_checks_never_reuse_download_snapshot(tmp_path, selection):
    seed = Seedbox(SimpleNamespace(enabled=True), tmp_path)
    seed.child = lambda: object()
    seed.status = lambda **kw: {"ready": True}
    seed.execute = Mock(
        side_effect=[
            {"status": 200, "body": "first"},
            {"status": 200, "body": "second"},
        ]
    )
    assert [
        seed.rpc("torrents/info", "GET", {"filter": selection})["body"]
        for _ in range(2)
    ] == ["first", "second"]
