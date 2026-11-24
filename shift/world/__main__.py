"""The world as a process: the control surface and the three vendor servers.

    uv run python -m shift.world

Four ports in one process, because they share one simulator: a restart through
`deployments` has to move the metrics `monitoring` returns, and that is only
true if there is one `Simulator` behind all of them.

`SHIFT_WORLD_HOST` decides the bind address and defaults to loopback. The
containers set `0.0.0.0` (`docs/compose.yaml`); a server bound to `localhost`
passes every in-process test and is unreachable the moment anything addresses
it across a network (`02-first-line/00-index.md`, Review Focus 6).
"""

from __future__ import annotations

import asyncio
import os

import uvicorn

from shift.telemetry.otel import configure
from shift.world.control import CONTROL_PORT, MCP_PORTS, MountedServer, World, build_control_app

HOST = "SHIFT_WORLD_HOST"


async def serve(host: str) -> None:
    world = World()
    apps = {CONTROL_PORT: build_control_app(world)}
    apps |= {port: MountedServer(world, name) for name, port in MCP_PORTS.items()}
    servers = [
        uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning"))
        for port, app in apps.items()
    ]
    await asyncio.gather(*(server.serve() for server in servers))


def main() -> None:
    # Before the ports open, so a span raised while serving the first request
    # has somewhere to go. With no `OTEL_EXPORTER_OTLP_ENDPOINT` this records
    # and drops, which is what running the world by hand should do.
    configure("world")
    asyncio.run(serve(os.getenv(HOST, "127.0.0.1")))


if __name__ == "__main__":
    main()
