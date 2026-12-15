"""Administrator-requested observations. Never start clients or change a route."""

import re
import threading
import time

from fastapi import HTTPException


# The provider image does not necessarily ship wg. Ask the verified relay image
# to read the kernel's timestamp in that provider's network namespace. The tool
# prints public peer IDs too, so only the newest timestamp may leave the helper.
HANDSHAKE = """
import subprocess
result = subprocess.run(
    ["wg", "show", "tun0", "latest-handshakes"],
    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=4,
)
if result.returncode == 0:
    times = [int(line.split()[1]) for line in result.stdout.splitlines()
             if len(line.split()) == 2 and line.split()[1].isdigit()]
    print(max(times, default=0))
"""


def latest_handshake(runtime, shared, provider):
    try:
        # Docker cannot restrict NET_ADMIN to just this one read. Keep it
        # inside a fixed, short-lived, read-only helper without host mounts.
        image = shared.ensure_image()
        if not re.fullmatch("sha256:[0-9a-f]{64}", image):
            return None
        output = runtime.docker().containers.run(
            image,
            command=["-I", "-B", "-c", HANDSHAKE],
            entrypoint=["python3"],
            network_mode="container:" + provider.id,
            cap_drop=["ALL"],
            cap_add=["NET_ADMIN"],
            security_opt=["no-new-privileges:true"],
            read_only=True,
            remove=True,
            pids_limit=12,
            mem_limit="48m",
            restart_policy={"Name": "no"},
            labels={"org.mediahub.managed-component": "vpn-handshake-check"},
            stderr=False,
        )
        if re.fullmatch(rb"[0-9]{1,11}\s?", output):
            stamp = int(output)
            if 0 < stamp <= time.time():
                return stamp
    except Exception:
        pass
    return None


def routes_to_tunnel(client):
    # A kernel lookup for a documentation-only address sends no packets.
    result = client.exec_run(
        ["ip", "-4", "route", "get", "192.0.2.1"], user="1000:1000"
    )
    if (
        result.exit_code
        or not isinstance(result.output, bytes)
        or len(result.output) > 2048
    ):
        return None
    match = re.search(rb"\bdev\s+(\S+)", result.output.split(b"\n", 1)[0])
    return match.group(1) == b"tun0" if match else None


class RouteCheck:
    def __init__(self, runtime, shared, seedbox):
        self.runtime, self.shared, self.seedbox = runtime, shared, seedbox
        self.slot = threading.Lock()

    @staticmethod
    def identity(provider):
        if not provider:
            return None
        provider.reload()
        state = provider.attrs["State"]
        if not state.get("Running") or not state.get("StartedAt"):
            return None
        return provider.id, state["StartedAt"]

    def inspect(self, profile):
        if not self.runtime.enabled:
            raise HTTPException(409, "Enable the VPN runtime before checking the route")
        if not self.slot.acquire(False):
            raise HTTPException(409, "A route check is already running")
        try:
            return self._inspect(profile)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                409, "Check the profile and try the route again"
            ) from None
        finally:
            self.slot.release()

    def _inspect(self, profile):
        provider = self.runtime.container(profile)
        initial = self.identity(provider)
        if not initial:
            raise HTTPException(409, "Start this profile before checking the route")
        stamp = latest_handshake(self.runtime, self.shared, provider)
        result = "unassigned"
        with self.seedbox.lock:
            settings = self.seedbox.settings()
            if settings.get("enabled") and settings.get("profileId") == profile:
                result = "unavailable"
                status = self.seedbox.status()
                child = self.seedbox.child()
                if status.get("ready") and child:
                    generation = self.seedbox.generation(
                        provider, self.seedbox.observed(profile)
                    )
                    client_start = self.identity(child)
                    if client_start and self.seedbox.bound(child, provider, generation):
                        route = routes_to_tunnel(child)
                        if (
                            client_start != self.identity(self.seedbox.child())
                            or self.seedbox.settings() != settings
                            or not self.seedbox.status().get("ready")
                        ):
                            raise HTTPException(
                                409, "The client changed. Check the route again"
                            )
                        if route is not None:
                            result = "tun0" if route else "unexpected"
            if initial != self.identity(self.runtime.container(profile)):
                raise HTTPException(409, "The profile changed. Check the route again")
        return {
            "checkedAt": int(time.time()),
            "handshakeAt": stamp,
            "mediaSeed": result,
        }
