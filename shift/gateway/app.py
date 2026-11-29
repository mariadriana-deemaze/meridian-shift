"""The gateway as one server, with the four behind it under their own names."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastmcp import FastMCP

from shift.gateway.middleware import SEAT_HEADER, UNKNOWN, Audit, SeatPolicy
from shift.telemetry.otel import serving

GATEWAY = "shift-gateway"


def build_gateway(
    servers: dict[str, FastMCP],
    *,
    seat_of: Callable[[Any], str] | None = None,
    audit: Audit | None = None,
    names: dict[str, dict[str, str]] | None = None,
) -> tuple[FastMCP, Audit]:
    """One server in front of the four, speaking dotted names."""
    written = audit if audit is not None else Audit()
    gateway = FastMCP(GATEWAY)
    for name, server in sorted(servers.items()):
        renamed = names[name] if names is not None else _dotted(name, server)
        gateway.mount(server, tool_names=renamed)
    gateway.add_middleware(SeatPolicy(seat_of or from_header, written))
    return gateway, written


def build_remote_gateway(
    upstreams: dict[str, str],
    *,
    seat_of: Callable[[Any], str] | None = None,
    audit: Audit | None = None,
) -> tuple[FastMCP, Audit]:
    """The same gateway over the network: one proxy per upstream url."""
    from fastmcp.server.providers.proxy import FastMCPProxy

    proxied: dict[str, FastMCP] = {
        name: FastMCPProxy(client_factory=_factory(name, url))
        for name, url in sorted(upstreams.items())
    }
    return build_gateway(proxied, seat_of=seat_of, audit=audit, names=_dotted_from_lock(proxied))


def _dotted_from_lock(servers: dict[str, FastMCP]) -> dict[str, dict[str, str]]:
    """`{server: {bare: dotted}}`, taken from the committed catalogue."""
    from shift.gateway.catalogue import locked

    names: dict[str, dict[str, str]] = {server: {} for server in servers}
    for (server, tool), _ in locked().items():
        if server in names:
            names[server][tool] = f"{server}.{tool}"
    return names


def _factory(server: str, url: str) -> Callable[[], Any]:
    """A client onto one upstream, carrying that server's current token."""
    from fastmcp import Client

    def connect() -> Any:
        return Client(url, auth=current_tokens().get(server))

    return connect


def current_tokens() -> dict[str, str]:
    """The open incident's credentials, from the control surface."""
    import os

    import httpx2

    base = os.getenv("SHIFT_CONTROL_URL", "http://world:8000").rstrip("/")
    secret = os.environ.get("SHIFT_CONTROL_TOKEN", "")
    try:
        # Blocking, inside the loop, on purpose: a client factory cannot be
        # awaited. One hop on the same bridge, and the timeout is short so a
        # hung world stalls this connection rather than the whole gateway.
        answer = httpx2.get(
            f"{base}/tokens",
            headers={"authorization": f"Bearer {secret}"},
            timeout=5.0,
        )
        answer.raise_for_status()
        body = answer.json()
        # The one place the door learns which incident it is serving. It
        # never opens one, and an unattributable span still counts in the
        # totals.
        serving(str(body.get("incident_id", "")))
        return dict(body.get("tokens", {}))
    except Exception:  # the world is not up, or no incident is open
        return {}


def _dotted(server_name: str, server: FastMCP) -> dict[str, str]:
    """`get_device_datapoints` -> `monitoring.get_device_datapoints`."""
    return {tool.name: f"{server_name}.{tool.name}" for tool in _resolve(server.list_tools())}


def _resolve(coroutine: Any) -> Any:
    """Run a coroutine whether or not a loop is already turning."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coroutine).result()


def from_header(context: Any) -> str:
    """The seat the caller presented, over HTTP."""
    try:
        from fastmcp.server.dependencies import get_http_headers

        return get_http_headers().get(SEAT_HEADER, UNKNOWN)
    except Exception:  # no HTTP request in progress
        return UNKNOWN
