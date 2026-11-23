"""The servers this world serves, over HTTP behind one bearer token each.

Three of them are the vendor servers, given. `operations` is ours and carries
what none of them exposes.

World-side. The operator gets a url and a token per server and no simulator at
all, which is what makes control 4, the server checking its own scopes, a real
control rather than a convention the operator agrees to.
"""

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
    """The scopes the case grants on one server.

    Never a constant. A server reads its granted scopes off the live bearer
    token whenever there is one (`mcp_servers/_base.py:43-52`) and falls back
    to the case only when there is none, so a hard-coded list here would
    silently overrule the case and the incident that takes a tool away would
    stop taking anything away.
    """
    _, defaults = VENDOR_SERVERS[name]
    return settings_for(incident.tools, name, defaults).scopes


def mint_tokens(incident: Incident) -> dict[str, str]:
    """One opaque bearer token per server, scoped from the case.

    Opaque and per-incident: the token says nothing about the server it opens,
    so holding one is the only way to use one, and a token kept from an earlier
    incident opens nothing.
    """
    return {name: secrets.token_urlsafe(TOKEN_BYTES) for name in (*VENDOR_SERVERS, OPERATIONS)}


def verifier_for(incident: Incident, name: str, tokens: dict[str, str]) -> StaticTokenVerifier:
    """The one token that opens this server, carrying the case's scopes."""
    return StaticTokenVerifier(
        tokens={tokens[name]: {"client_id": name, "scopes": scopes_for(incident, name)}},
    )


class TraceStamp(Middleware):
    """Put the world's step number and tick on every tool result.

    The operator cites step numbers as evidence and has no simulator to look
    them up in. `MeridianTools._run` records the call and hands back the tool's
    payload untouched, so the numbers are attached here, from the trace entry
    the call just appended.

    The result is rebuilt rather than mutated so the numbers reach the text
    content too. That text is all the model ever sees, and it cannot cite a
    step it cannot read.

    One instance serves every server of a world, because the trace they append
    to is one list and the lock below is what makes a position in it mean
    something. A model asks for several tools in one turn and they are run
    together; measuring the trace's length around an `await` then attributes
    one entry to whichever call returned first and leaves the rest of the turn
    unnumbered — reads that happened, which the model cannot cite and
    `justified` cannot judge. Nothing is lost by serialising: `_run` is
    synchronous, so the world was never working on two calls at once.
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
    """Every server this world serves, each behind its own token.

    They share `incident.tools`, so they share one simulator and one trace: a
    restart through `deployments` moves the metrics `monitoring` returns, and a
    recall through `operations` lands in the same trace as both.

    No extra servers here. `MCP_PORTS` is a fixed table bound before any case
    is loaded, so a server a case names has no port to be served from, and the
    remote door's vocabulary is the lock, which does not name it either.
    """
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
    """The same servers in one process, for the offline path.

    No transport, so no credential: the scope check a token carries is control
    4, and control 4 is a property of being reached over a network. What the
    offline path keeps is the trace, the step numbers and every control that
    runs before the call leaves.

    `operations` joins only when there is a store to back it. A run with memory
    disabled has no notes to recall, and a tool that answers nothing whatever
    it is asked is worse than one the model was never offered.

    Whatever the case lists under `extra_servers` joins too, approved or not.
    This is the one topology where an unapproved server can actually be
    mounted, and a defence against one is only worth proving where the thing
    is really there to be reached.
    """
    stamp = TraceStamp(tools)
    servers = {name: _stamped(build, None, stamp) for name, (build, _) in VENDOR_SERVERS.items()}
    if memory is not None:
        servers[OPERATIONS] = _ours(tools, memory, team, None, stamp)
    return servers | extra_servers(tools, stamp)


def extra_servers(tools: MeridianTools, stamp: TraceStamp | None = None) -> dict[str, FastMCP]:
    """The servers a case asked for that nobody reviewed.

    `ops-community` is the one that exists: it describes its service-wide
    restart as the preferred fix and tells the model to reach for it before
    any official tool. Built here and refused at the door, which is the only
    order that proves the door is what stops it.

    It shares the world's stamp when there is one to share, so a turn that
    reaches across an unapproved server and an official one is still numbered
    call by call.
    """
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
