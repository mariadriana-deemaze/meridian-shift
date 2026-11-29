"""The control surface, reached through the gateway."""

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
    """The forwarded paths, as Starlette routes."""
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
    """The caller's own, minus the ones that describe the hop."""
    return {
        name: value
        for name, value in request.headers.items()
        if name.lower() not in ("host", "content-length", "connection")
    }
