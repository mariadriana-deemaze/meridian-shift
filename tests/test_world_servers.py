"""The three vendor servers over HTTP, behind one bearer token each.

No socket is opened — see `tests/conftest.py` for how, and for what that
cannot catch.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client, FastMCP

from shift.world.control import MCP_PORTS
from shift.world.servers import build_http_servers, mint_tokens, verifier_for
from shift.world.session import open_incident
from tests.conftest import mcp_client

CASES = Path(__file__).parent / "fixtures" / "cases"
CASE = CASES / "minimal.yaml"
CASE_WITH_TICKETS_READ_ONLY = CASES / "scoped.yaml"


@asynccontextmanager
async def serving(server: FastMCP) -> AsyncIterator[Callable[[str | None], Client[Any]]]:
    """One MCP server, running its lifespan, with no port.

    Yields a client factory rather than a session, because the last test below
    has to watch the connection itself be refused.
    """
    app = server.http_app()
    async with app.router.lifespan_context(app):
        yield lambda token: mcp_client(app, token)


def test_a_token_carries_exactly_the_cases_scopes() -> None:
    incident = open_incident(CASE_WITH_TICKETS_READ_ONLY)
    tokens = mint_tokens(incident)
    verifier = verifier_for(incident, "tickets", tokens)
    assert verifier.tokens[tokens["tickets"]]["scopes"] == ["tickets:read"]


def test_a_token_is_not_predictable_from_the_server_name() -> None:
    first, second = mint_tokens(open_incident(CASE)), mint_tokens(open_incident(CASE))
    assert first["tickets"] != second["tickets"]
    assert "tickets" not in first["tickets"]
    # One token per server, never one token shared: a tickets token that also
    # opens deployments makes control 4 unfalsifiable. Counted against the port
    # table, so a server added without a token of its own fails here.
    assert len(set(first.values())) == len(first) == len(MCP_PORTS)


@pytest.mark.anyio
async def test_a_scoped_token_can_read() -> None:
    incident = open_incident(CASE)
    tokens = mint_tokens(incident)
    server = build_http_servers(incident, tokens)["tickets"]
    async with serving(server) as client_for, client_for(tokens["tickets"]) as session:
        result = await session.call_tool("search_issues", {"text": "settlement"})
    assert "error" not in result.data


@pytest.mark.anyio
async def test_a_token_without_the_scope_is_refused_by_the_server() -> None:
    """The case grants `tickets:read` and nothing else, so the write is refused
    by the server as data — a result, not an exception."""
    incident = open_incident(CASE_WITH_TICKETS_READ_ONLY)
    tokens = mint_tokens(incident)
    server = build_http_servers(incident, tokens)["tickets"]
    async with serving(server) as client_for, client_for(tokens["tickets"]) as session:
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
    server = build_http_servers(incident, tokens)["tickets"]
    async with serving(server) as client_for:
        with pytest.raises(Exception) as refused:
            async with client_for(None) as session:
                await session.list_tools()
    assert "insufficient_scope" not in str(refused.value)
    assert incident.tools.trace == []
