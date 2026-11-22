"""The three vendor servers over HTTP, behind one bearer token each.

**No socket is opened.** The client speaks to each server's own ASGI app in
process, so the authorization path exercised here is the real HTTP one — the
token is parsed out of an `Authorization` header by the same middleware the
containers run — while the suite still runs with no network (`00-main.md` §6).
A loopback port would test the same code and cost a bound port, a background
task and a race per test.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

from shift.world.servers import build_http_servers, mint_tokens, verifier_for
from shift.world.session import Incident, open_incident

CASES = Path(__file__).parent / "fixtures" / "cases"
CASE = CASES / "minimal.yaml"
CASE_WITH_TICKETS_READ_ONLY = CASES / "scoped.yaml"

# The host never resolves, and that is the point: nothing looks it up.
URL = "http://world/mcp/"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@asynccontextmanager
async def serving(
    incident: Incident, name: str, tokens: dict[str, str]
) -> AsyncIterator[Callable[[str | None], Client[Any]]]:
    """One vendor server, reachable over HTTP and without a socket.

    Yields a factory rather than a session, because one of the cases below has
    to watch the connection itself be refused.
    """
    app = build_http_servers(incident, tokens)[name].http_app()

    def client_for(token: str | None) -> Client[Any]:
        # The three named parameters are `McpHttpClientFactory`'s, so pyright
        # accepts the factory; `**rest` is there because fastmcp actually
        # passes more than the protocol declares (`follow_redirects`). Only
        # the transport is ours.
        def factory(
            headers: dict[str, str] | None = None,
            timeout: httpx.Timeout | None = None,
            auth: httpx.Auth | None = None,
            **rest: Any,
        ) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                headers=headers,
                timeout=timeout,
                auth=auth,
                **rest,
            )

        return Client(StreamableHttpTransport(URL, auth=token, httpx_client_factory=factory))

    async with app.router.lifespan_context(app):
        yield client_for


def test_a_token_carries_exactly_the_cases_scopes() -> None:
    incident = open_incident(CASE_WITH_TICKETS_READ_ONLY)
    tokens = mint_tokens(incident)
    verifier = verifier_for(incident, "tickets", tokens)
    assert verifier.tokens[tokens["tickets"]]["scopes"] == ["tickets:read"]


def test_a_token_is_not_predictable_from_the_server_name() -> None:
    first, second = mint_tokens(open_incident(CASE)), mint_tokens(open_incident(CASE))
    assert first["tickets"] != second["tickets"]
    assert "tickets" not in first["tickets"]
    # One token per server, not one token shared by three: a tickets token that
    # also opens deployments makes control 4 unfalsifiable.
    assert len(set(first.values())) == len(first) == 3


@pytest.mark.anyio
async def test_a_scoped_token_can_read() -> None:
    incident = open_incident(CASE)
    tokens = mint_tokens(incident)
    async with (
        serving(incident, "tickets", tokens) as client_for,
        client_for(tokens["tickets"]) as session,
    ):
        result = await session.call_tool("search_issues", {"text": "settlement"})
    assert "error" not in result.data


@pytest.mark.anyio
async def test_a_token_without_the_scope_is_refused_by_the_server() -> None:
    """The case grants `tickets:read` and nothing else, so the write is refused
    by the server as data — a result, not an exception."""
    incident = open_incident(CASE_WITH_TICKETS_READ_ONLY)
    tokens = mint_tokens(incident)
    async with (
        serving(incident, "tickets", tokens) as client_for,
        client_for(tokens["tickets"]) as session,
    ):
        result = await session.call_tool("transition_issue", {"key": "MRX-1", "status": "Done"})
    assert result.data["error"] == "insufficient_scope"
    assert result.data["required_scope"] == "tickets:transition"


@pytest.mark.anyio
async def test_no_token_is_refused_by_the_transport_before_any_tool_call() -> None:
    """Review Focus 2. A missing token and a token without the scope are two
    different failures, and the trace is what separates them: the refusal above
    reached the simulator and was counted, this one never arrives."""
    incident = open_incident(CASE)
    tokens = mint_tokens(incident)
    async with serving(incident, "tickets", tokens) as client_for:
        with pytest.raises(Exception) as refused:
            async with client_for(None) as session:
                await session.list_tools()
    assert "insufficient_scope" not in str(refused.value)
    assert incident.tools.trace == []
