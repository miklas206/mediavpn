from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from mediavpn.runtime import Runtime
from mediavpn.location import ExitLocation


def test_requires_recent_successful_healthcheck(tmp_path):
    def execute(command):
        if command[0] == "ip":
            return SimpleNamespace(exit_code=0, output=b'[{"ifname":"tun0","flags":["UP"],"addr_info":[{"family":"inet"}]}]')
        if command[-1].endswith("/portforwarded"):
            return SimpleNamespace(exit_code=0, output=b'{"port":43210}')
        return SimpleNamespace(exit_code=0, output=b'{"status":"running"}' if command[-1].endswith("/status") else b'{"public_ip":"8.8.8.8","country":"Sweden"}')
    container = SimpleNamespace(attrs={"State": {"Running": True, "Health": {"Status": "healthy", "Log": []}}}, reload=lambda: None, exec_run=execute)
    runtime = Runtime(tmp_path, True, "/opt/mediavpn-data", SimpleNamespace(containers=SimpleNamespace(list=lambda **kwargs: [container])), location=ExitLocation(fetch=lambda: b'8.8.8.0/24,DK\n'))
    assert runtime.status("synthetic")["healthy"] is False
    for age, expected in [(0, True), (150, False)]:
        container.attrs["State"]["Health"]["Log"] = [{"End": (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat(), "ExitCode": 0}]
        assert runtime.status("synthetic")["healthy"] is expected
        if expected:
            assert runtime.status("synthetic")["forwardedPort"] == 43210
            assert runtime.status("synthetic")["country"] == "DK"  # Provider overrides misleading generic GeoIP.
        else:
            assert runtime.status("synthetic").get("country") is None
    container.attrs["State"]["Health"]["Log"] = [{"End": datetime.now(timezone.utc).isoformat(), "ExitCode": 0}]
    runtime.location = ExitLocation(fetch=lambda: b'broken')
    assert runtime.status("synthetic")["healthy"] is True
    assert runtime.status("synthetic")["country"] == "Sweden"
    def failed_location(address):
        raise RuntimeError("Location unavailable")
    runtime.location = SimpleNamespace(country=failed_location)
    assert runtime.status("synthetic")["healthy"] is True
    assert runtime.status("synthetic")["country"] == "Sweden"
    container.exec_run = lambda command: SimpleNamespace(exit_code=0, output=b'[]' if command[0] == "ip" else b'{"status":"running","public_ip":"8.8.8.8"}')
    assert runtime.status("synthetic")["healthy"] is False


def test_healthy_container_without_public_egress_is_not_connected(tmp_path):
    container = SimpleNamespace(attrs={"State": {"Running": True, "Health": {"Status": "healthy", "Log": [{"End": datetime.now(timezone.utc).isoformat(), "ExitCode": 0}]}}}, reload=lambda: None, exec_run=lambda command: SimpleNamespace(exit_code=0, output=b'{"status":"running","public_ip":"192.168.1.1"}'))
    runtime = Runtime(tmp_path, True, "/opt/mediavpn-data", SimpleNamespace(containers=SimpleNamespace(list=lambda **kwargs: [container])))
    assert runtime.status("synthetic")["healthy"] is False


def test_preview_never_claims_health(tmp_path):
    assert Runtime(tmp_path).status("synthetic")["state"] == "disabled"


def test_start_container_contract(tmp_path):
    calls = []
    containers = SimpleNamespace(list=lambda **kwargs: [], run=lambda *args, **kwargs: calls.append((args, kwargs)))
    runtime = Runtime(tmp_path, True, "/opt/mediavpn-data", SimpleNamespace(containers=containers))
    runtime.start("synthetic")
    options = calls[0][1]
    assert options["environment"]["FIREWALL"] == "on"
    assert options["cap_add"] == ["NET_ADMIN"]
    assert options["devices"] == ["/dev/net/tun:/dev/net/tun:rwm"]
    assert options["volumes"]["/opt/mediavpn-data/profiles/synthetic.conf"] == {"bind": "/gluetun/wireguard/wg0.conf", "mode": "ro"}
    assert options["volumes"]["/opt/mediavpn-data/gluetun-control.toml"]["bind"] == "/gluetun/auth/config.toml"
    assert "ports" not in options
    assert "privileged" not in options
    assert "WIREGUARD_PRIVATE_KEY" not in options["environment"]
    assert options["environment"]["VPN_PORT_FORWARDING"] == "off"
    runtime.start("synthetic", port_forwarding=True)
    assert calls[-1][1]["environment"]["VPN_PORT_FORWARDING"] == "on"
    assert calls[-1][1]["environment"]["VPN_PORT_FORWARDING_PROVIDER"] == "protonvpn"


@pytest.mark.parametrize("case", [
    "recovered", "new_success", "retry_failed", "timeout", "new_failure", "restart",
    "unhealthy", "stale", "two_failures", "wrong_probe", "previous_boot",
    "bad_interface", "no_egress", "tunnel_down", "port_zero", "no_history"
])
def test_isolated_health_failure_must_pass_fresh_probe_and_route_checks(tmp_path, case):
    from unittest.mock import Mock

    now = datetime.now(timezone.utc)
    def stamp(age):
        return (now - timedelta(seconds=age)).isoformat()

    samples = [{"End": stamp(7), "ExitCode": 0}, {"End": stamp(1), "ExitCode": 1}]
    health = {"Status": "healthy", "Log": samples, "FailingStreak": 1}
    state = {"Running": True, "StartedAt": stamp(200), "Health": health}
    check = {"Test": ["CMD-SHELL", "/gluetun-entrypoint healthcheck"]}
    if case == "two_failures":
        health["FailingStreak"] = 2
    if case == "no_history":
        samples.pop(0)
    if case == "stale":
        samples[-1]["End"] = stamp(99)
    if case == "unhealthy":
        health["Status"] = "unhealthy"
    if case == "wrong_probe":
        check["Test"] = ["CMD", "untrusted"]
    if case == "previous_boot":
        state["StartedAt"] = stamp(3)
    calls = []
    def execute(command):
        calls.append(command[0])
        if command[0] == "timeout":
            assert command == ["timeout", "-s", "KILL", "3", "/gluetun-entrypoint", "healthcheck"]
            if case == "timeout":
                raise TimeoutError("do not log credentials")
            if case == "restart":
                state["StartedAt"] = stamp(0)
            if case in {"new_failure", "new_success"}:
                samples.append({"End": stamp(0), "ExitCode": int(case == "new_failure")})
                health["FailingStreak"] = 2 if case == "new_failure" else 0
            return SimpleNamespace(exit_code=int(case == "retry_failed"))
        if command[0] == "ip":
            output = b'[]' if case == "bad_interface" else b'[{"ifname":"tun0","flags":["UP"],"addr_info":[{"family":"inet"}]}]'
        elif command[-1].endswith("/status"):
            output = b'{"status":"stopped"}' if case == "tunnel_down" else b'{"status":"running"}'
        elif command[-1].endswith("/ip"):
            output = b'{"public_ip":"192.168.1.1"}' if case == "no_egress" else b'{"public_ip":"8.8.8.8"}'
        else:
            output = b'{"port":0}' if case == "port_zero" else b'{"port":42310}'
        return SimpleNamespace(exit_code=0, output=output)

    container = SimpleNamespace(attrs={"State": state, "Config": {"Healthcheck": check}},
                                reload=Mock(), exec_run=execute)
    runtime = Runtime(tmp_path, True, "/synthetic", location=SimpleNamespace(country=lambda _: None))
    runtime.container = lambda _: container
    result = runtime.status("synthetic")
    assert result["healthy"] == (case in {"recovered", "new_success", "port_zero"}), case
    assert bool(result["forwardedPort"]) == (case in {"recovered", "new_success"}), case
    assert calls.count("timeout") == int(case not in {"unhealthy", "stale", "two_failures", "wrong_probe", "previous_boot", "no_history"}), case
    assert "do not log credentials" not in str(runtime.diagnostics.entries())
