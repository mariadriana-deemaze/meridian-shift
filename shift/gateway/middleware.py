"""The door. One place every tool call passes, and the only one."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware, MiddlewareContext

from shift.gateway import policy
from shift.telemetry.otel import decided_at_the_door

SEAT_HEADER = "x-shift-seat"
UNKNOWN = "unknown"
BROKEN = "tool_failed"

# An argument the model left out is the model's to fix, and a retry is how it
# finds out. Matched on fastmcp's own wording, which it raises both for that
# and for a tool that threw; the tests either side notice a change.
FIXABLE_BY_THE_MODEL = "Missing required argument"


@dataclass
class Audit:
    """Every decision the door made, in order."""

    records: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])

    def write(self, **record: Any) -> None:
        self.records.append(record)

    def last(self) -> dict[str, Any]:
        return self.records[-1]


class SeatPolicy(Middleware):
    """Refuse what this seat may not do, and record what it did."""

    def __init__(self, seat_of: Callable[[Any], str], audit: Audit) -> None:
        self.seat_of = seat_of
        self.audit = audit

    async def on_call_tool(self, context: MiddlewareContext[Any], call_next: Any) -> Any:
        seat = self.seat_of(context)
        tool = getattr(context.message, "name", "")
        arguments = dict(getattr(context.message, "arguments", {}) or {})

        refused = policy.check(seat, tool, arguments) or await self._unchanged(context, tool)
        error = refused["error"] if refused is not None else ""
        # Before the branch, so an allowance is recorded too. Observation
        # beside the audit and never instead of it: the audit is the record a
        # review reads, the span is what the spend table joins on.
        decided_at_the_door(error, tool, seat)
        if refused is not None:
            self.audit.write(seat=seat, tool=tool, verdict="refused", error=error)
            return _as_result(refused)

        self.audit.write(seat=seat, tool=tool, verdict="allowed", error=None)
        try:
            return await call_next(context)
        except ToolError as broken:
            if FIXABLE_BY_THE_MODEL in str(broken):
                raise
            # `_as_result` below says a refusal is a result and never an
            # exception. A tool that threw is the same thing arriving by
            # another route, and it needs the same answer.
            #
            # `monitoring.get_device` raises on every valid call, reading
            # `link.source` off a `sim.state.links` that holds tuples, and
            # `meridian/` is not ours to repair. Unhandled it reaches the model
            # as a retry no argument satisfies; the retries run out, the agent
            # run ends, and in the orchestrated arm that is the seat. The
            # record then blames control 0 for a vendor crash, which is a
            # refusal counted against the wrong thing.
            #
            # Never retryable: no number of attempts repairs a broken tool,
            # and saying otherwise buys the same loop one request at a time.
            # It carries no step, so the mirror drops it and nothing can cite
            # it as evidence.
            return _as_result({"error": f"{BROKEN}: {broken}", "retryable": False})

    async def _unchanged(self, context: MiddlewareContext[Any], tool: str) -> dict[str, Any] | None:
        """Is this still the tool the lock recorded?"""
        description = await _description(context, tool)
        server, _, bare = tool.partition(".")
        if policy.approved(server, bare, description):
            return None
        return policy.refusal(
            policy.DESCRIPTION_CHANGED,
            f"{tool} does not match the approved catalogue",
        )

    async def on_list_tools(self, context: MiddlewareContext[Any], call_next: Any) -> Any:
        """What a seat is shown is what it may call."""
        seat = self.seat_of(context)
        listed = await call_next(context)
        return [
            tool
            for tool in listed
            if policy.allowed(seat, tool.name)
            and policy.approved(*_split(tool.name), tool.description)
        ]


def _split(tool: str) -> tuple[str, str]:
    server, _, bare = tool.partition(".")
    return server, bare


async def _description(context: MiddlewareContext[Any], tool: str) -> str | None:
    """What the model would be told this tool does, right now."""
    server = getattr(getattr(context, "fastmcp_context", None), "fastmcp", None)
    if server is None:
        return None
    found = await server.get_tool(tool)
    return getattr(found, "description", None)


def _as_result(refusal: dict[str, Any]) -> Any:
    """A refusal is a result the model reads, never an exception."""
    from fastmcp.tools import ToolResult

    return ToolResult(structured_content=refusal)
