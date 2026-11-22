"""The three vendor servers, served over HTTP behind one bearer token each.

World-side. The operator gets a url and a token per server and no simulator at
all, which is what makes control 4 — the server checking its own scopes — a
real control rather than a convention the operator agrees to.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from fastmcp.server.middleware import Middleware, MiddlewareContext
from fastmcp.tools import ToolResult

from meridian.mcp_servers import deployments, monitoring, tickets
from meridian.mcp_servers._base import settings_for
from meridian.tools import MeridianTools
from shift.world.session import Incident

# Builder and defaults paired, so neither can arrive without the other.
# `meridian.mcp_servers.build_servers` is not used: it takes no `auth`, and an
# unauthenticated server would answer every call from anyone who found it.
VENDOR_SERVERS: dict[str, tuple[Callable[..., FastMCP], dict[str, Any]]] = {
    "tickets": (tickets.build, tickets.DEFAULTS),
    "monitoring": (monitoring.build, monitoring.DEFAULTS),
    "deployments": (deployments.build, deployments.DEFAULTS),
}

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
    return {name: secrets.token_urlsafe(TOKEN_BYTES) for name in VENDOR_SERVERS}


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
    """

    def __init__(self, tools: MeridianTools) -> None:
        self.tools = tools

    async def on_call_tool(self, context: MiddlewareContext[Any], call_next: Any) -> ToolResult:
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
    """The three vendor servers, each behind its own token.

    They share `incident.tools`, so they share one simulator and one trace: a
    restart through `deployments` moves the metrics `monitoring` returns.
    """
    return {
        name: _stamped(build, incident.tools, verifier_for(incident, name, tokens))
        for name, (build, _) in VENDOR_SERVERS.items()
    }


def build_local_servers(tools: MeridianTools) -> dict[str, FastMCP]:
    """The same three servers in one process, for the offline path.

    No transport, so no credential: the scope check a token carries is control
    4, and control 4 is a property of being reached over a network. What the
    offline path keeps is the trace, the step numbers and every control that
    runs before the call leaves.
    """
    return {name: _stamped(build, tools, None) for name, (build, _) in VENDOR_SERVERS.items()}


def _stamped(build: Callable[..., FastMCP], tools: MeridianTools, auth: Any) -> FastMCP:
    server = build(tools, auth=auth)
    server.add_middleware(TraceStamp(tools))
    return server
