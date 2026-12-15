import threading
from types import SimpleNamespace as NS

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from mediavpn.app import create_app
from mediavpn.route_check import RouteCheck, latest_handshake, routes_to_tunnel
from test_app import login
from test_configuration import CONFIG, KEY


def fake(identifier):
    return NS(
        id=identifier,
        attrs={"State": {"Running": True, "StartedAt": "1"}},
        reload=lambda: None,
    )


def fixture():
    vpn, client = fake("vpn"), fake("client")
    settings = {"enabled": True, "profileId": "p"}

    def execute(args, user):
        assert args == ["ip", "-4", "route", "get", "192.0.2.1"] and user == "1000:1000"
        return NS(exit_code=0, output=b"192.0.2.1 dev tun0 src 192.0.2.3")

    client.exec_run = execute

    def run(image, **kwargs):
        assert kwargs["read_only"] and kwargs["remove"] and not kwargs.get("volumes")
        assert kwargs["network_mode"] == "container:vpn"
        assert kwargs["cap_drop"] == ["ALL"]
        assert kwargs["cap_add"] == ["NET_ADMIN"]
        return b"1712345678\n"

    runtime = NS(
        enabled=True, container=lambda p: vpn, docker=lambda: NS(containers=NS(run=run))
    )
    shared = NS(ensure_image=lambda: "sha256:" + "1" * 64)
    seedbox = NS(
        lock=threading.Lock(),
        settings=lambda: settings.copy(),
        child=lambda: client,
        status=lambda: {"ready": True},
        generation=lambda *a: "version",
        observed=lambda p: {},
        bound=lambda *a: True,
    )
    return RouteCheck(runtime, shared, seedbox), vpn, client, settings


def test_route_and_handshake_are_separate_and_require_a_verified_client():
    check, vpn, client, settings = fixture()
    state = check.inspect("p")
    assert state["handshakeAt"] == 1712345678 and state["mediaSeed"] == "tun0"
    settings["profileId"] = "other"
    assert check.inspect("p")["mediaSeed"] == "unassigned"
    settings["profileId"] = "p"
    check.seedbox.bound = lambda *a: False
    assert check.inspect("p")["mediaSeed"] == "unavailable"
    check.seedbox.bound = lambda *a: True
    check.seedbox.status = lambda: {"ready": False}
    assert check.inspect("p")["mediaSeed"] == "unavailable"
    check.slot.acquire()
    with pytest.raises(HTTPException, match="already running"):
        check.inspect("p")


@pytest.mark.parametrize(
    "reply, state",
    [
        (b"dev eth0", False),
        (b"dev tun01", False),
        (b"", None),
        (b"unknown", None),
        (b"dev tun0 " * 2048, None),
    ],
)
def test_wrong_or_missing_client_route_is_not_success(reply, state):
    client = NS(exec_run=lambda *a, **kw: NS(exit_code=0, output=reply))
    assert routes_to_tunnel(client) is state


@pytest.mark.parametrize(
    "data", [b"0", b"private peer 12345", b"99999999999", b"", None]
)
def test_bad_handshake_is_not_a_timestamp(data):
    check, vpn, _, _ = fixture()
    check.runtime.docker = lambda: NS(containers=NS(run=lambda *a, **kw: data))
    assert latest_handshake(check.runtime, check.shared, vpn) is None


@pytest.mark.parametrize("target", ["vpn", "client"])
def test_restart_does_not_attest_a_different_container(target):
    check, vpn, client, settings = fixture()

    def change(*a, **kw):
        (vpn if target == "vpn" else client).attrs["State"]["StartedAt"] = "2"
        return NS(exit_code=0, output=b"dev tun0")

    client.exec_run = change
    with pytest.raises(HTTPException, match="changed"):
        check.inspect("p")


def test_preview_does_not_touch_docker_and_requires_csrf(tmp_path):
    client = TestClient(create_app(tmp_path, "http://testserver"))
    login(client)
    profile = client.post(
        "/api/profiles", json={"name": "Test", "configuration": CONFIG}
    ).json()
    path = "/api/profiles/" + profile["id"] + "/check-route"
    result = client.post(path)
    assert result.status_code == 409 and KEY not in result.text
    assert client.post(path, headers={"X-MediaVPN-CSRF": "invalid"}).status_code == 403
