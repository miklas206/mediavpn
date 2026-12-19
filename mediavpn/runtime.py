import ipaddress
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import PurePosixPath

from fastapi import HTTPException

from .diagnostics import Diagnostics, container_fields, error_fields
from .location import ExitLocation
from .proton import ProtonSelector, selected_configuration

OWNER = "org.mediahub.mediavpn.owner"


class Runtime:
    def __init__(self, data, enabled=False, host_data=None, client=None, location=None):
        self.data = data
        self.diagnostics = Diagnostics(data)
        self.enabled = enabled
        self.host_data = PurePosixPath(host_data) if host_data else None
        self.client = client
        self.location = location or ExitLocation()
        self.selector = ProtonSelector()
        self.image = os.environ.get("MEDIAVPN_GLUETUN_IMAGE", "qmcgaw/gluetun:v3.40.0")
        self.shared_profile = lambda: None
        self.shared_endpoint = lambda: None
        self.stop_shared = lambda: None
        self.web_targets = lambda: []
        self.stop_web = lambda: None
        self.stop_dependents = lambda identifier: None

    def docker(self):
        if not self.enabled or not self.host_data or not self.host_data.is_absolute() or ".." in self.host_data.parts:
            raise HTTPException(409, "VPN-runtime er ikke aktiveret. Preview starter ingen tunneler.")
        if self.client is None:
            import docker
            self.client = docker.from_env(timeout=10)
        return self.client

    def container(self, identifier):
        client = self.docker()
        rows = client.containers.list(all=True, filters={"label": [f"{OWNER}=mediavpn", f"org.mediahub.mediavpn.profile={identifier}"]})
        rows = [row for row in rows if getattr(row, "labels", {}).get("org.mediahub.vpn.shared-gateway") != "mediavpn"
                and not getattr(row, "labels", {}).get("org.mediahub.mediavpn.helper")]
        if len(rows) > 1:
            raise HTTPException(409, "Profilen har flere runtime-containere; kontroller installationen")
        return rows[0] if rows else None

    @staticmethod
    def age(timestamp, now):
        try:
            return (now - datetime.fromisoformat(timestamp.replace("Z", "+00:00"))).total_seconds()
        except (AttributeError, ValueError, TypeError, OverflowError):
            return float("inf")

    def health_failure(self, container, identifier, status, health):
        """One isolated failure may be superseded only by a new successful live probe."""
        if health.get("Status") != "healthy":
            return "docker_health_not_healthy"
        entries = health.get("Log") or []
        now = datetime.now(timezone.utc)
        sample = entries[-1] if entries else {}
        age = self.age(sample.get("End"), now)
        if not 0 <= age < 90:
            return "health_evidence_missing_or_stale"
        code = sample.get("ExitCode")
        if type(code) is int and code == 0:
            return None

        # Docker checks every 5 s. Only retry a single recent failure after a
        # success on the same boot. Never run a command read from Docker metadata.
        started = status.get("StartedAt")
        previous = entries[-2] if len(entries) >= 2 else {}
        previous_age = self.age(previous.get("End"), now)
        check = container.attrs.get("Config", {}).get("Healthcheck", {})
        if (type(code) is not int or health.get("FailingStreak") != 1
                or age >= 10 or not age < previous_age < 90
                or not previous_age <= self.age(started, now) < float("inf")
                or type(previous.get("ExitCode")) is not int or previous["ExitCode"] != 0
                or check.get("Test") != ["CMD-SHELL", "/gluetun-entrypoint healthcheck"]):
            return "health_check_failed"
        result = container.exec_run(["timeout", "-s", "KILL", "3", "/gluetun-entrypoint", "healthcheck"])
        if result.exit_code != 0:
            return "health_recheck_failed"
        container.reload()
        current = container.attrs["State"]
        latest = current.get("Health", {})
        log = latest.get("Log") or []
        last = log[-1] if log else {}
        last_age = self.age(last.get("End"), datetime.now(timezone.utc))
        if (not current.get("Running") or current.get("StartedAt") != started
                or latest.get("Status") != "healthy" or not 0 <= last_age < 10
                or (last.get("ExitCode") != 0 and
                    (latest.get("FailingStreak") != 1 or last != sample))):
            return "health_changed_during_recheck"
        self.diagnostics.record("provider.rechecked", profile=identifier,
                                reason="isolated_failure_confirmed_healthy", exitCode=code)
        return None

    def status(self, identifier):
        if not self.enabled:
            return {"state": "disabled", "healthy": False, "checkedAt": time.time(), "publicIp": None, "forwardedPort": None}
        stage = "container_inspection"
        reason = "provider_missing"
        try:
            container = self.container(identifier)
            if not container:
                state = "stopped"
            else:
                container.reload()
                status = container.attrs.get("State", {})
                health = status.get("Health", {})
                state = "unverified" if status.get("Running") else "stopped"
                reason = "provider_stopped"
                if status.get("Running"):
                    stage = "provider_health_check"
                    reason = self.health_failure(container, identifier, status, health)
                if reason is None:
                    stage = "provider_control_api"
                    tunnel = self.control(container, "/v1/vpn/status")
                    address = self.control(container, "/v1/publicip/ip")
                    public_ip = ipaddress.ip_address(address.get("public_ip", ""))
                    stage = "tunnel_interface_inspection"
                    interface = container.exec_run(["ip", "-j", "address", "show", "tun0"])
                    if interface.exit_code or len(interface.output) > 16384:
                        raise ValueError("VPN interface unavailable")
                    interfaces = json.loads(interface.output)
                    interface_ready = isinstance(interfaces, list) and any(isinstance(row, dict) and row.get("ifname") == "tun0" and "UP" in row.get("flags", []) and any(item.get("family") == "inet" for item in row.get("addr_info", []) if isinstance(item, dict)) for row in interfaces)
                    reason = "tunnel_not_running" if tunnel.get("status") != "running" else "public_egress_not_global_ipv4" if public_ip.version != 4 or not public_ip.is_global else "tunnel_interface_not_ready"
                    if tunnel.get("status") == "running" and public_ip.version == 4 and public_ip.is_global and interface_ready:
                        forwarded_port = None
                        port_pending = False
                        try:
                            forwarding = self.control(container, "/v1/openvpn/portforwarded")
                            port = forwarding.get("port")
                            port_pending = type(port) is int and port == 0
                            if type(port) is int and 1 <= port <= 65535:
                                forwarded_port = port
                        except Exception as error:
                            self.diagnostics.record("provider.forwarding_error", profile=identifier, reason="forwarding_control_api", **error_fields(error))
                            pass
                        try:
                            country = self.location.country(str(public_ip))
                        except Exception:
                            country = None  # Informational location cannot close a verified tunnel gate.
                        labels = getattr(container, "labels", {})
                        if not country:
                            reported = address.get("country")
                            if isinstance(reported, str) and re.fullmatch(r"[A-Za-z][A-Za-z .'-]{1,59}", reported) and reported.lower() not in {"unknown", "n/a", "none"}:
                                country = reported
                        return {"state": "connected", "healthy": True, "checkedAt": time.time(), "publicIp": str(public_ip), "forwardedPort": forwarded_port, **({"portPending": True} if port_pending else {}), "country": country or None, "selectedServer": labels.get("org.mediahub.mediavpn.server"), "latencyMs": labels.get("org.mediahub.mediavpn.latency")}
            self.diagnostics.record("provider.blocked", profile=identifier, reason=reason)
            return {"state": state, "healthy": False, "checkedAt": time.time(), "publicIp": None, "forwardedPort": None}
        except HTTPException:
            raise
        except Exception as error:
            self.diagnostics.record("provider.observation_error", profile=identifier, reason=stage, **error_fields(error))
            return {"state": "unavailable", "healthy": False, "checkedAt": time.time(), "publicIp": None, "forwardedPort": None}

    @staticmethod
    def control(container, path):
        result = container.exec_run(["wget", "-q", "-T", "4", "-O", "-", "http://127.0.0.1:8000" + path])
        if result.exit_code or len(result.output) > 16384:
            raise ValueError("VPN control response unavailable")
        data = json.loads(result.output)
        if not isinstance(data, dict):
            raise ValueError("Invalid VPN control response")
        return data

    def start(self, identifier, port_forwarding=False, auto_country=None):
        shared = self.shared_profile() == identifier
        endpoint = self.shared_endpoint() if shared else (self.relay_endpoint(identifier) if hasattr(self, "relay_endpoint") else None)
        marker = str(endpoint) if endpoint else ""
        targets = ",".join(self.web_targets()) if shared else ""
        try:
            container = self.container(identifier)
            mode = auto_country or ""
            if container:
                container.reload()
                expected = "on" if port_forwarding else "off"
                environment = container.attrs.get("Config", {}).get("Env", [])
                compatible = container.labels.get("org.mediahub.mediavpn.auto-country", "") == mode
                compatible = compatible and container.labels.get("org.mediahub.mediavpn.shared", "") == marker
                compatible = compatible and container.labels.get("org.mediahub.mediavpn.web-targets", "") == targets
                running = container.attrs.get("State", {}).get("Running")
                if compatible and (not mode or running) and f"VPN_PORT_FORWARDING={expected}" in environment and container.labels.get("org.mediahub.mediavpn.runtime") == "2":
                    if not container.attrs.get("State", {}).get("Running"):
                        container.start()
                    return
                self.diagnostics.record("provider.replace", profile=identifier, reason="runtime_contract_changed_or_stopped",
                                        **container_fields(container), changed=",".join(key for key, matches in {
                                            "country": container.labels.get("org.mediahub.mediavpn.auto-country", "") == mode,
                                            "shared": container.labels.get("org.mediahub.mediavpn.shared", "") == marker,
                                            "webTargets": container.labels.get("org.mediahub.mediavpn.web-targets", "") == targets,
                                            "forwarding": f"VPN_PORT_FORWARDING={expected}" in environment,
                                            "runtime": container.labels.get("org.mediahub.mediavpn.runtime") == "2",
                                            "running": bool(running),
                                        }.items() if not matches))
                self.stop_dependents(identifier)
                container.stop(timeout=10)
                if shared:
                    self.stop_web()
                    self.stop_shared()
                container.remove()
            filename = f"{identifier}.conf"
            labels = {OWNER: "mediavpn", "org.mediahub.mediavpn.profile": identifier, "org.mediahub.mediavpn.runtime": "2"}
            labels["org.mediahub.mediavpn.shared"] = marker
            labels["org.mediahub.mediavpn.web-targets"] = targets
            if auto_country:
                if not port_forwarding:
                    raise HTTPException(409, "Automatisk servervalg kræver Proton NAT-PMP")
                server = self.selector.choose(auto_country)
                self.diagnostics.record("provider.server_selected", profile=identifier, selectedServer=server["hostname"])
                configuration = selected_configuration((self.data / "profiles" / filename).read_text(), server)
                filename = f"{identifier}.auto.conf"
                descriptor = os.open(self.data / "profiles" / filename, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(descriptor, "w") as output:
                    output.write(configuration)
                (self.data / "profiles" / filename).chmod(0o600)
                labels.update({"org.mediahub.mediavpn.auto-country": auto_country, "org.mediahub.mediavpn.server": server["hostname"], "org.mediahub.mediavpn.latency": str(server["latencyMs"])})
            control_config = self.data / "gluetun-control.toml"
            control_config.write_text('[[roles]]\nname = "mediavpn-status"\nroutes = ["GET /v1/vpn/status", "GET /v1/publicip/ip", "GET /v1/openvpn/portforwarded"]\nauth = "none"\n')
            control_config.chmod(0o600)
            extra = {}
            if endpoint:
                extra["ports"] = {"51879/udp": (endpoint[0], endpoint[1])}
            self.diagnostics.record("provider.create_requested", profile=identifier, reason="desired_provider_missing_or_replaced")
            created = self.docker().containers.run(
                self.image, name=f"mediavpn-{identifier}", detach=True,
                labels=labels,
                environment={"VPN_SERVICE_PROVIDER": "custom", "VPN_TYPE": "wireguard", "FIREWALL": "on", "UPDATER_PERIOD": "0", "HTTP_CONTROL_SERVER_ADDRESS": "127.0.0.1:8000", "VPN_PORT_FORWARDING": "on" if port_forwarding else "off", "VPN_PORT_FORWARDING_PROVIDER": "protonvpn", "FIREWALL_INPUT_PORTS": "51879" if endpoint else "", "FIREWALL_OUTBOUND_SUBNETS": targets},
                volumes={str(self.host_data / "profiles" / filename): {"bind": "/gluetun/wireguard/wg0.conf", "mode": "ro"}, str(self.host_data / control_config.name): {"bind": "/gluetun/auth/config.toml", "mode": "ro"}},
                cap_add=["NET_ADMIN"], devices=["/dev/net/tun:/dev/net/tun:rwm"],
                sysctls={"net.ipv6.conf.all.disable_ipv6": "1", "net.ipv6.conf.default.disable_ipv6": "1", **({"net.ipv4.ip_forward": "1"} if endpoint else {})},
                security_opt=["no-new-privileges:true"], restart_policy={"Name": "no"},
                log_config={"Type": "json-file", "Config": {"max-size": "5m", "max-file": "2"}},
                **extra,
            )
            self.diagnostics.record("provider.created", profile=identifier, **container_fields(created))
        except HTTPException:
            raise
        except Exception as error:
            self.diagnostics.record("provider.start_failed", profile=identifier, **error_fields(error))
            raise HTTPException(503, "VPN kunne ikke startes. Kontroller Docker, image og TUN-adgang.") from None

    def stop(self, identifier, remove=False):
        if not self.enabled:
            return
        try:
            self.diagnostics.record("provider.stop_intent", profile=identifier)
            self.stop_dependents(identifier)
            if self.shared_profile() == identifier:
                self.stop_shared()
                self.stop_web()
            container = self.container(identifier)
            if container:
                self.diagnostics.record("provider.stop_requested", profile=identifier, **container_fields(container))
                container.stop(timeout=10)
                if remove:
                    container.remove()
        except HTTPException:
            raise
        except Exception as error:
            self.diagnostics.record("provider.stop_failed", profile=identifier, **error_fields(error))
            raise HTTPException(503, "VPN kunne ikke stoppes; profilen og noeglen er bevaret") from None
