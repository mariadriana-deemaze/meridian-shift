"""The gateway as one server, with the four behind it under their own names.

Mounted with an explicit rename rather than `namespace=`. The namespace form
produces `monitoring_get_device_datapoints`; the world's trace, every check
file and `SEAT_TOOLS` all say `monitoring.get_device_datapoints`, and two
spellings for one tool is how a policy and a test end up disagreeing while
both look right.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastmcp import FastMCP

from shift.gateway.middleware import SEAT_HEADER, UNKNOWN, Audit, SeatPolicy

GATEWAY = "shift-gateway"


def build_gateway(
    servers: dict[str, FastMCP],
    *,
    seat_of: Callable[[Any], str] | None = None,
    audit: Audit | None = None,
) -> tuple[FastMCP, Audit]:
    """One server in front of the four, speaking dotted names.

    Returns the audit alongside, because a caller that cannot read the audit
    cannot check the door made the decision it claims to have made.
    """
    written = audit if audit is not None else Audit()
    gateway = FastMCP(GATEWAY)
    for name, server in sorted(servers.items()):
        gateway.mount(server, tool_names=_dotted(name, server))
    gateway.add_middleware(SeatPolicy(seat_of or from_header, written))
    return gateway, written


def build_remote_gateway(
    upstreams: dict[str, str],
    *,
    seat_of: Callable[[Any], str] | None = None,
    audit: Audit | None = None,
) -> tuple[FastMCP, Audit]:
    """The same gateway over the network: one proxy per upstream url.

    `FastMCPProxy` is what makes this the same object as the in-memory one —
    the mounting, the renaming and the middleware are identical, so what the
    offline suite proves about the policy is true of the deployed door too.
    """
    from fastmcp import Client
    from fastmcp.server.providers.proxy import FastMCPProxy

    proxied: dict[str, FastMCP] = {
        name: FastMCPProxy(client_factory=_factory(Client, url))
        for name, url in sorted(upstreams.items())
    }
    return build_gateway(proxied, seat_of=seat_of, audit=audit)


def _factory(client: Any, url: str) -> Callable[[], Any]:
    return lambda: client(url)


def _dotted(server_name: str, server: FastMCP) -> dict[str, str]:
    """`get_device_datapoints` -> `monitoring.get_device_datapoints`.

    `mount` wants the rename map up front and the only way to enumerate a
    server's tools is async, so this has to resolve a coroutine from
    synchronous code. The Lead builds a seat's toolsets from inside a running
    loop when it dispatches, where a bare `asyncio.run` raises — hence the
    thread. It is a listing, so it is cheap and it does not touch the world.
    """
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
    """The seat the caller presented, over HTTP.

    Unknown when there is no header, and `UNKNOWN` is in no seat's table, so
    an unidentified caller is refused everything rather than defaulted to
    something permissive.
    """
    try:
        from fastmcp.server.dependencies import get_http_headers

        return get_http_headers().get(SEAT_HEADER, UNKNOWN)
    except Exception:  # no HTTP request in progress
        return UNKNOWN
