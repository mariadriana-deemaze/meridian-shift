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
