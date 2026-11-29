"""The operator's MCP client and its mirror of the world's trace."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from fastmcp import FastMCP
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.tools import RunContext
from pydantic_ai.toolsets import AbstractToolset, WrapperToolset

from shift.operator.guardrails.pii import masking

GATEWAY = "gateway"

# Anthropic rejects any name outside `^[a-zA-Z0-9_-]{1,128}$`, and the
# project's vocabulary uses a dot.
SEPARATOR = "."
FLATTENED = "_"

# The mirror a run is filling, for the runner to read back. A ContextVar
# because a shift runs several incidents in one process.
_FILLING: ContextVar[TraceMirror | None] = ContextVar("filling", default=None)

# Attached per toolset, never set by the model.
SEAT_HEADER = "x-shift-seat"


@dataclass
class MirroredCall:
    """One call, as the operator was told about it."""

    step: int
    tool: str
    args: dict[str, Any]
    failed: bool
    # `get_alert(alert_id=...)` names the device it concerns only in its answer.
    result: Mapping[str, Any] | None = None
    # `ToolCall` has no field for it. Free here, since a toolset is per seat.
    seat: str = ""


@dataclass
class TraceMirror:
    """The operator's running account of the world's trace."""

    calls: list[MirroredCall] = field(default_factory=list)
    # The usage counter, caught on the way past. A delegating arm spends most of
    # its requests inside its seats, and a run that raises has no result to read.
    spent: Any = None

    def record(self, tool: str, args: Mapping[str, Any], result: Any, seat: str = "") -> None:
        """Mirror one result, if it carried a step number."""
        if not isinstance(result, Mapping):
            return
        step = result.get("step")
        if not isinstance(step, int) or isinstance(step, bool):
            return
        self.calls.append(
            MirroredCall(
                step,
                tool,
                dict(args),
                failed=isinstance(result.get("error"), str),
                result=result,
                seat=seat,
            )
        )

    def step_for(self, tool: str, args: Mapping[str, Any]) -> int | None:
        """The step a call on this exact target can be cited as, or None."""
        wanted = dict(args)
        matching = [
            call.step
            for call in self.calls
            if call.tool == tool and call.args == wanted and not call.failed
        ]
        return matching[-1] if matching else None

    def steps(self) -> list[tuple[int, str]]:
        """Every mirrored call, in step order, as the trace is compared."""
        return sorted((call.step, call.tool) for call in self.calls)

    def by_seat(self) -> dict[str, str]:
        """Step number to the seat that made it. String keys, because a record
        is JSON."""
        return {str(call.step): call.seat for call in self.calls if call.seat}

    @classmethod
    def rebuilt(cls, trace: list[dict[str, Any]]) -> TraceMirror:
        """A mirror for an operator that lost its own, from the world's trace.

        The one thing a restarted operator cannot recompute. Failures stay failed
        and answers carry over, so a resumed incident is gated like a fresh one.
        """
        mirror = cls()
        for call in trace:
            answered = call.get("result")
            mirror.calls.append(
                MirroredCall(
                    step=int(call["step"]),
                    tool=str(call["tool"]),
                    args=dict(call.get("args") or {}),
                    failed=call.get("error") is not None,
                    result=answered if isinstance(answered, dict) else None,
                )
            )
        return mirror


@contextmanager
def filling() -> Iterator[TraceMirror]:
    """Hold one mirror for the length of a run, and let the runner have it."""
    mirror = TraceMirror()
    token = _FILLING.set(mirror)
    try:
        yield mirror
    finally:
        _FILLING.reset(token)


def current_mirror() -> TraceMirror:
    """The run's mirror, or a fresh one if nothing holds one. An arm built
    outside a run has no runner to report to."""
    held = _FILLING.get()
    return held if held is not None else TraceMirror()


def toolsets_for(
    seat: str,
    servers: Mapping[str, str],
    tokens: Mapping[str, str],
    mirror: TraceMirror,
) -> list[MCPToolset[Any]]:
    """One toolset per server, each recording into `mirror`."""
    return [
        MCPToolset(
            endpoint,
            id=name,
            auth=tokens.get(name),
            headers={SEAT_HEADER: seat},
            process_tool_call=_mirroring(name, mirror, seat),
        )
        for name, endpoint in servers.items()
    ]


def gated_toolsets(
    seat: str,
    servers: Mapping[str, FastMCP],
    mirror: TraceMirror,
    audit: Any = None,
) -> list[MCPToolset[Any]]:
    """One toolset, onto the gateway, in this process."""
    from shift.gateway.app import build_gateway

    gateway, _ = build_gateway(dict(servers), seat_of=lambda _: seat, audit=audit)
    return [MCPToolset(gateway, id=GATEWAY, process_tool_call=_mirroring(None, mirror, seat))]


def for_model(toolsets: list[AbstractToolset[Any]]) -> list[AbstractToolset[Any]]:
    """The same tools, under names a provider will accept."""
    return [_Flattened(toolset) for toolset in toolsets]


@dataclass
class _Flattened(WrapperToolset[Any]):
    """`monitoring.get_device_datapoints` out, `monitoring_get_device_datapoints` in."""

    dotted: dict[str, str] = field(default_factory=dict)

    async def get_tools(self, ctx: RunContext[Any]) -> dict[str, Any]:
        from dataclasses import replace

        flattened: dict[str, Any] = {}
        for name, tool in (await super().get_tools(ctx)).items():
            flat = name.replace(SEPARATOR, FLATTENED, 1)
            if flat == name:
                flattened[name] = tool
                continue
            self.dotted[flat] = name
            flattened[flat] = replace(
                tool, toolset=self, tool_def=replace(tool.tool_def, name=flat)
            )
        return flattened

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[Any], tool: Any
    ) -> Any:
        from dataclasses import replace

        original = self.dotted.get(name, name)
        return await super().call_tool(
            original,
            tool_args,
            replace(ctx, tool_name=original),
            replace(tool, tool_def=replace(tool.tool_def, name=original)),
        )


def _mirroring(server: str | None, mirror: TraceMirror, seat: str) -> Any:
    """Mask both directions, then record the result on its way to the model."""

    async def process(ctx: RunContext[Any], call_tool: Any, name: str, args: dict[str, Any]) -> Any:
        # The one place every seat's calls cross. A ContextVar set this deep
        # would not reach the runner.
        mirror.spent = ctx.usage

        async def call_and_record(tool: str, sent: dict[str, Any]) -> Any:
            result = await call_tool(tool, sent)
            mirror.record(tool if server is None else f"{server}.{tool}", sent, result, seat)
            return result

        return await masking(call_and_record)(name, args)

    return process
