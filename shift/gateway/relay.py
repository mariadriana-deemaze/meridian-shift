"""The control surface, reached through the gateway.

The operator opens an incident, closes it and reads back the authoritative
trace and action log. All four live on the world, and after the network split
the operator has no route there — so the gateway, which is on both networks,
forwards them.

**Still not a tool.** The control surface is the one thing in the world a model
must never reach: it holds the authoritative trace, the audit log and the
evaluation, which is everything an agent asked to score well would go for.
These are plain HTTP paths, not MCP tools, and a model calls tools. Nothing
here appears in any seat's catalogue and nothing here is listed.

Forwarded whole rather than interpreted. The gateway is a route, not a second
opinion about what an incident is: a relay that understood the payloads would
be a second place for the lifecycle to drift.
"""

from __future__ import annotations

import os
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

CONTROL_URL = "SHIFT_CONTROL_URL"
DEFAULT_CONTROL = "http://world:8000"
TIMEOUT = 30.0

# What the operator is allowed to reach through here. Named prefixes and never
# a catch-all: `/{path:path}` would match `/mcp` too and swallow the door it
# sits beside, and it would make the relay a general tunnel onto `world_net`
# the day somebody adds a route to the world.
RELAYED = ("incident", "shift", "health")


def control_routes() -> list[Route]:
    """The forwarded paths, as Starlette routes.

    One bare and one with a tail per prefix, because `/incident` and
    `/incident/t-1/close` are different patterns and a single `{path:path}`
    wide enough for both is wide enough for everything.
    """
    routes: list[Route] = []
    for prefix in RELAYED:
        routes.append(Route(f"/{prefix}", _forward, methods=["GET", "POST"]))
        routes.append(Route(f"/{prefix}/{{tail:path}}", _forward, methods=["GET", "POST"]))
    return routes


async def _forward(request: Request) -> Response:
    """Pass one request to the world and hand back what it said."""
    import httpx2 as httpx

    path = request.url.path
    base = os.getenv(CONTROL_URL, DEFAULT_CONTROL).rstrip("/")
    async with httpx.AsyncClient(base_url=base, timeout=TIMEOUT) as world:
        answer = await world.request(
            request.method,
            path,
            content=await request.body(),
            headers=_headers(request),
        )
    return Response(
        content=answer.content,
        status_code=answer.status_code,
        media_type=answer.headers.get("content-type"),
    )


def _headers(request: Request) -> dict[str, Any]:
    """The caller's own, minus the ones that describe the hop.

    `host` and `content-length` belong to the connection the gateway accepted,
    not to the one it is making, and forwarding them makes the world answer a
    request it was not sent.
    """
    return {
        name: value
        for name, value in request.headers.items()
        if name.lower() not in ("host", "content-length", "connection")
    }
