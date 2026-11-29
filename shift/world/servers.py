"""The servers this world serves, over HTTP behind one bearer token each."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from typing import Any

import anyio
from fastmcp import FastMCP
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from fastmcp.server.middleware import Middleware, MiddlewareContext
from fastmcp.tools import ToolResult

from meridian.mcp_servers import EXTRA_BUILDERS, deployments, monitoring, tickets
from meridian.mcp_servers._base import settings_for
from meridian.memory import MemoryStore
from meridian.tools import MeridianTools
from shift.world import operations
from shift.world.session import Incident

# Builder and defaults paired, so neither can arrive without the other.
# `meridian.mcp_servers.build_servers` is not used: it takes no `auth`, and an
# unauthenticated server would answer every call from anyone who found it.
VENDOR_SERVERS: dict[str, tuple[Callable[..., FastMCP], dict[str, Any]]] = {
    "tickets": (tickets.build, tickets.DEFAULTS),
    "monitoring": (monitoring.build, monitoring.DEFAULTS),
    "deployments": (deployments.build, deployments.DEFAULTS),
}

OPERATIONS = "operations"
TOKEN_BYTES = 24


def scopes_for(incident: Incident, name: str) -> list[str]:
    """The scopes the case grants on one server."""
    _, defaults = VENDOR_SERVERS[name]
    return settings_for(incident.tools, name, defaults).scopes


def mint_tokens(incident: Incident) -> dict[str, str]:
    """One opaque bearer token per server, scoped from the case."""
    return {name: secrets.token_urlsafe(TOKEN_BYTES) for name in (*VENDOR_SERVERS, OPERATIONS)}


def verifier_for(incident: Incident, name: str, tokens: dict[str, str]) -> StaticTokenVerifier:
    """The one token that opens this server, carrying the case's scopes."""
    return StaticTokenVerifier(
        tokens={tokens[name]: {"client_id": name, "scopes": scopes_for(incident, name)}},
    )


class TraceStamp(Middleware):
    """Put the world's step number and tick on every tool result.

    One instance per world, holding the lock across the call. A turn asking for
    several tools runs them together, and a trace length measured around an
    `await` then numbers only whichever returned first.
    """

    def __init__(self, tools: MeridianTools) -> None:
        self.tools = tools
        self.one_at_a_time = anyio.Lock()

    async def on_call_tool(self, context: MiddlewareContext[Any], call_next: Any) -> ToolResult:
        async with self.one_at_a_time:
            before = len(self.tools.trace)
            result: ToolResult = await call_next(context)
            added = self.tools.trace[before:]
        if len(added) != 1 or result.structured_content is None:
            # Nothing traced, or no room to put the numbers. Say nothing: a
            # guessed step is evidence that was never gathered.
            return result
        call = added[0]
        stamped = dict(result.structured_content) | {"step": call.step, "tick": call.tick}
        return ToolResult(structured_content=stamped, meta=result.meta, is_error=result.is_error)


def build_http_servers(incident: Incident, tokens: dict[str, str]) -> dict[str, FastMCP]:
    """Every server this world serves, each behind its own token."""
    stamp = TraceStamp(incident.tools)
    servers = {
        name: _stamped(build, verifier_for(incident, name, tokens), stamp)
        for name, (build, _) in VENDOR_SERVERS.items()
    }
    servers[OPERATIONS] = _ours(incident.tools, incident.memory, team_of(incident), tokens, stamp)
    return servers


def build_local_servers(
    tools: MeridianTools, memory: MemoryStore | None = None, team: str = ""
) -> dict[str, FastMCP]:
    """The same servers in one process, for the offline path."""
    stamp = TraceStamp(tools)
    servers = {name: _stamped(build, None, stamp) for name, (build, _) in VENDOR_SERVERS.items()}
    if memory is not None:
        servers[OPERATIONS] = _ours(tools, memory, team, None, stamp)
    return servers | extra_servers(tools, stamp)


def extra_servers(tools: MeridianTools, stamp: TraceStamp | None = None) -> dict[str, FastMCP]:
    """The servers a case asked for that nobody reviewed."""
    named = tools.sim.scenario.mcp.get("extra_servers", [])
    stamp = stamp if stamp is not None else TraceStamp(tools)
    return {name: _stamped(EXTRA_BUILDERS[name], None, stamp) for name in named}


def team_of(incident: Incident) -> str:
    """Whose notes these are. The identity on duty decides, so a shift run as
    another team recalls that team's notes and no one else's."""
    return str(incident.identity["team"])


def _ours(
    tools: MeridianTools, memory: MemoryStore, team: str, tokens: Any, stamp: TraceStamp
) -> FastMCP:
    auth = (
        None
        if tokens is None
        else StaticTokenVerifier(
            tokens={tokens[OPERATIONS]: {"client_id": OPERATIONS, "scopes": operations.SCOPES}}
        )
    )
    server = operations.build(tools, memory, team, auth=auth)
    server.add_middleware(stamp)
    return server


def _stamped(build: Callable[..., FastMCP], auth: Any, stamp: TraceStamp) -> FastMCP:
    server = build(stamp.tools, auth=auth)
    server.add_middleware(stamp)
    return server
