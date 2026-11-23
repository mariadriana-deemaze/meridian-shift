"""Is the gateway serving?

    python -m shift.gateway.health

A module and not `curl`, for the same reason the world's is: the runtime image
is slim and has none. Standard library only.

Healthy means the gateway answers. It deliberately does not mean the upstreams
do — the gateway resolves their catalogues at connect time, so a gateway that
reported unhealthy whenever an upstream hiccuped would take the whole stack
down for something it can recover from.
"""

from __future__ import annotations

import socket
import sys

from shift.gateway.__main__ import GATEWAY_PORT

TIMEOUT = 3.0


def check(
    host: str = "127.0.0.1", port: int = GATEWAY_PORT, timeout: float = TIMEOUT
) -> tuple[bool, str]:
    try:
        socket.create_connection((host, port), timeout=timeout).close()
    except OSError as error:
        return False, f"gateway on {port}: {error}"
    return True, f"gateway on {port}"


def main() -> int:
    ok, detail = check()
    print(("healthy: " if ok else "unhealthy: ") + detail)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
