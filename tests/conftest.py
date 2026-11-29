"""Shared test plumbing: the anyio backend, and HTTP without a socket."""

from __future__ import annotations

from typing import Any

import httpx2 as httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

# The host never resolves, and that is the point: nothing looks it up.
HOST = "http://world"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def http_client(app: Any) -> httpx.AsyncClient:
    """A plain HTTP client onto an ASGI app, for the non-MCP control surface."""
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=HOST)


def asgi_factory(app: Any, spy: list[dict[str, str]] | None = None) -> Any:
    """An `McpHttpClientFactory` that talks to `app` instead of to a port."""

    # The three named parameters are `McpHttpClientFactory`'s, so pyright
    # accepts the factory; `**rest` is there because fastmcp actually passes
    # more than the protocol declares (`follow_redirects`). Only the transport
    # is ours.
    def factory(
        headers: dict[str, str] | None = None,
        timeout: httpx.Timeout | None = None,
        auth: httpx.Auth | None = None,
        **rest: Any,
    ) -> httpx.AsyncClient:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            headers=headers,
            timeout=timeout,
            auth=auth,
            **rest,
        )
        if spy is not None:
            client.event_hooks["request"].append(_recording(spy))
        return client

    return factory


def _recording(spy: list[dict[str, str]]) -> Any:
    async def record(request: Any) -> None:
        spy.append(dict(request.headers))

    return record


def mcp_client(app: Any, token: str | None) -> Client[Any]:
    """An MCP client onto a server's ASGI app, carrying a bearer token."""
    return Client(
        StreamableHttpTransport(f"{HOST}/mcp/", auth=token, httpx_client_factory=asgi_factory(app))
    )
