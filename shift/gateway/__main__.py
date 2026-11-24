"""`python -m shift.gateway`, and the command that writes the lock.

    python -m shift.gateway            # serve on :8080
    python -m shift.gateway lock       # regenerate catalogue.lock.json

The lock is generated, never hand-written: a fingerprint typed by a person is
a fingerprint of whatever they believed the description said.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

HOST = "SHIFT_GATEWAY_HOST"
PORT = "SHIFT_GATEWAY_PORT"
GATEWAY_PORT = 8080
UPSTREAM = "SHIFT_UPSTREAM_"

# The catalogue is locked against a case that overrides nothing, which is what
# "approved" means: the servers as they ship. A case carrying `descriptions:`
# is the thing the lock exists to notice, so generating from one would bless
# what is being guarded against.
_FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "cases"
BASELINE_CASE = _FIXTURES / "minimal.yaml"


def upstreams() -> dict[str, str]:
    """Server name to url, from `SHIFT_UPSTREAM_MONITORING` and friends."""
    return {
        name[len(UPSTREAM) :].lower(): url
        for name, url in os.environ.items()
        if name.startswith(UPSTREAM) and url
    }


def catalogue_of(case: Path) -> list[dict[str, Any]]:
    """The servers as built in this process, which is what the lock records."""
    from meridian.memory import MemoryStore
    from shift.gateway.catalogue import describe
    from shift.world.servers import build_local_servers
    from shift.world.session import open_incident

    incident = open_incident(case)
    store = MemoryStore(Path(tempfile.mkdtemp(prefix="shift-lock-")) / "memory.db")
    return asyncio.run(describe(build_local_servers(incident.tools, store, "trading-ops")))


def lock(case: Path | None = None) -> Path:
    from shift.gateway.catalogue import write

    return write(catalogue_of(case or BASELINE_CASE))


def serve() -> None:
    """One proxy per upstream, mounted under its own name, behind the policy."""
    import uvicorn

    from shift.gateway.app import build_remote_gateway
    from shift.telemetry.otel import configure

    # The door raises a span per decision, so this has to happen before it
    # accepts anything. Which incident those spans belong to is learnt later,
    # when the door first brokers the world's credentials.
    configure("gateway")

    found = upstreams()
    if not found:
        raise SystemExit(
            f"No {UPSTREAM}* set. The gateway proxies the world's servers and "
            "has nothing to serve without their urls."
        )
    gateway, _ = build_remote_gateway(found)
    uvicorn.run(
        _served(gateway),
        host=os.getenv(HOST, "127.0.0.1"),
        port=int(os.getenv(PORT, str(GATEWAY_PORT))),
        log_level="warning",
    )


def _served(gateway: Any) -> Any:
    """The MCP app, with the relayed control paths beside it.

    One port, two surfaces. The MCP one is the door a model speaks through;
    the other is the lifecycle the duty runner drives, which the operator can
    no longer reach directly now that the world is on an internal network.

    Mounted so the MCP app keeps its own lifespan — the streamable-http
    session manager starts there, and a parent app that swallowed it would
    serve a gateway whose tools never initialise.
    """
    from starlette.applications import Starlette
    from starlette.routing import Mount

    from shift.gateway.relay import control_routes

    mcp = gateway.http_app()
    return Starlette(routes=[*control_routes(), Mount("/", app=mcp)], lifespan=mcp.lifespan)


def main(argv: list[str] | None = None) -> int:
    arguments = argv if argv is not None else sys.argv[1:]
    if arguments and arguments[0] == "lock":
        print(f"wrote {lock()}")
        return 0
    serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
