"""`python -m shift.gateway`, and the two commands beside it.

    python -m shift.gateway            # serve on :8080
    python -m shift.gateway lock       # regenerate catalogue.lock.json
    python -m shift.gateway seats      # print each seat's catalogue

The lock is generated, never hand-written: a fingerprint typed by a person is
a fingerprint of whatever they believed the description said.

`seats` exists because the alternative was a paragraph of README teaching
somebody `StreamableHttpTransport` to answer "what can Triage see". It lists
through `build_gateway`, so what it prints is what the policy will decide, not
a second reading of `SEAT_TOOLS`.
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

# What `seats` lists against when nothing else is named. A scored case rather
# than the fixture above: the point is seeing the catalogues a real incident
# serves.
DEFAULT_CASE = (
    Path(__file__).resolve().parents[2] / "scenarios" / "day-one" / "cases" / "inc-1-overrun.yaml"
)


def upstreams() -> dict[str, str]:
    """Server name to url, from `SHIFT_UPSTREAM_MONITORING` and friends."""
    return {
        name[len(UPSTREAM) :].lower(): url
        for name, url in os.environ.items()
        if name.startswith(UPSTREAM) and url
    }


def catalogues(case: Path | None = None) -> dict[str, list[str]]:
    """What each seat is offered, through the door that will judge it.

    Over the network when `SHIFT_UPSTREAM_*` names the world, in this process
    from a case otherwise. Both build the same `SeatPolicy`, so neither is a
    second opinion about the seat table — which a command that read
    `SEAT_TOOLS` and printed it would be.

    Remotely this needs an incident open, and opens one if none is. Each
    server accepts a token minted when an incident does, so an idle world has
    nothing for the door to pass on and every seat lists nothing. That is
    correct and it reads exactly like a broken gateway.
    """
    from shift.gateway.policy import SEAT_TOOLS

    found = upstreams()
    builder = _remote_listing(found, case) if found else _local_listing(case)
    return {seat: sorted(builder(seat)) for seat in sorted(SEAT_TOOLS)}


def _local_listing(case: Path | None) -> Any:
    """One gateway in this process, in front of one case's servers."""
    from meridian.memory import MemoryStore
    from shift.gateway.app import build_gateway
    from shift.world.servers import build_local_servers
    from shift.world.session import open_incident

    incident = open_incident(case or DEFAULT_CASE)
    store = MemoryStore(Path(tempfile.mkdtemp(prefix="shift-seats-")) / "memory.db")
    servers = build_local_servers(incident.tools, store, str(incident.identity["team"]))

    def listed(seat: str) -> list[str]:
        gateway, _ = build_gateway(servers, seat_of=lambda _: seat)
        return [tool.name for tool in asyncio.run(gateway.list_tools())]

    return listed


def _remote_listing(found: dict[str, str], case: Path | None) -> Any:
    """The door as it is actually running, asked once per seat."""
    from fastmcp import Client
    from fastmcp.client.transports import StreamableHttpTransport

    from shift.gateway.middleware import SEAT_HEADER

    _ensure_open(case)
    url = os.getenv("SHIFT_GATEWAY_SELF", f"http://127.0.0.1:{os.getenv(PORT, GATEWAY_PORT)}/mcp")

    def listed(seat: str) -> list[str]:
        async def ask() -> list[str]:
            transport = StreamableHttpTransport(url, headers={SEAT_HEADER: seat})
            async with Client(transport) as client:
                return [tool.name for tool in await client.list_tools()]

        return asyncio.run(ask())

    return listed


def _ensure_open(case: Path | None) -> None:
    """Open an incident unless the world already has one.

    Through the control surface, which is the only thing that can: the tokens
    are minted there and no model may reach it.
    """
    import httpx2

    base = os.getenv("SHIFT_CONTROL_URL", "http://world:8000").rstrip("/")
    headers = {"authorization": f"Bearer {os.environ.get('SHIFT_CONTROL_TOKEN', '')}"}
    if httpx2.get(f"{base}/health", timeout=10.0).json().get("incident"):
        return
    wanted = case or DEFAULT_CASE
    answer = httpx2.post(
        f"{base}/incident",
        json={"case": str(_in_container(wanted))},
        headers=headers,
        timeout=30.0,
    )
    answer.raise_for_status()


def _in_container(case: Path) -> Path:
    """The case path as the world sees it: `./scenarios` is mounted at /app."""
    parts = case.resolve().parts
    return Path("/app", *parts[parts.index("scenarios") :]) if "scenarios" in parts else case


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
    if arguments and arguments[0] == "seats":
        case = Path(arguments[1]) if len(arguments) > 1 else None
        for seat, tools in catalogues(case).items():
            print(f"{seat:9s} {len(tools):3d}  {', '.join(tools[:4])}{' …' if tools else ''}")
        return 0
    serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
