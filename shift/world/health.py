"""Is the world serving?

    python -m shift.world.health

A module and not `curl`, because the runtime image is slim and has no `curl`
(`docs/Dockerfile`). Standard library only, for the same reason: a healthcheck
that needs a third-party import fails for reasons that have nothing to do with
the thing it is checking.

Healthy means the control surface answers **and** all three MCP ports accept a
connection. It deliberately does not mean an incident is open: the operator is
what opens one, and the operator does not start until the world is healthy.
"""

from __future__ import annotations

import json
import socket
import sys
import urllib.error
import urllib.request

from shift.world.control import CONTROL_PORT, MCP_PORTS

TIMEOUT = 3.0


def check(host: str = "127.0.0.1", timeout: float = TIMEOUT) -> tuple[bool, str]:
    url = f"http://{host}:{CONTROL_PORT}/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            body = json.load(response)
    except (urllib.error.URLError, OSError, ValueError) as error:
        return False, f"control surface on {CONTROL_PORT}: {error}"
    if not body.get("ok"):
        return False, f"control surface on {CONTROL_PORT} reports {body}"

    for name, port in sorted(MCP_PORTS.items(), key=lambda item: item[1]):
        try:
            socket.create_connection((host, port), timeout=timeout).close()
        except OSError as error:
            return False, f"{name} on {port}: {error}"
    return True, f"control on {CONTROL_PORT}, servers on {sorted(MCP_PORTS.values())}"


def main() -> int:
    ok, detail = check()
    print(("healthy: " if ok else "unhealthy: ") + detail)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
