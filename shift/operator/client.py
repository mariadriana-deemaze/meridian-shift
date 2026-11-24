"""The operator's MCP client and its mirror of the world's trace.

The operator holds no simulator (`plan.md` §7.3). Reads, actions and memory
are all MCP calls, and the two things it still needs — trace step numbers and
the shift lifecycle — come to it rather than being fetched: the step rides
along on every tool result, and the lifecycle is the control surface, which no
model can reach.

So the mirror is **derived and never authoritative**. The world's trace is the
record; this is the operator's account of what it was told. The two are
compared in the suite rather than assumed equal.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from fastmcp import FastMCP
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.tools import RunContext
from pydantic_ai.toolsets import AbstractToolset, WrapperToolset

from shift.operator.guardrails.pii import masking

GATEWAY = "gateway"

# What a provider will accept as a tool name. Anthropic rejects anything outside
# `^[a-zA-Z0-9_-]{1,128}$`, so a dot is a 400 on the first request of any paid
# run — every tool, both arms, before a single token is spent.
SEPARATOR = "."
FLATTENED = "_"

# How the operator presents its seat. The gateway resolves the seat from the
# presented identity (`plan.md` §7.5) and arrives at `04-24x7/03`; until then
# the vendor servers ignore this header and the suite is what holds it in
# place. The model never sets it — it is attached per toolset, below.
SEAT_HEADER = "x-shift-seat"


@dataclass
class MirroredCall:
    """One call, as the operator was told about it."""

    step: int
    tool: str
    args: dict[str, Any]
    failed: bool
    # What it answered. Kept because a call's subject is not always in its
    # arguments: `get_alert(alert_id=...)` names the device it concerns only
    # here, and a gate that cannot see this refuses the most on-point read in
    # the trace.
    result: Mapping[str, Any] | None = None


@dataclass
class TraceMirror:
    """The operator's running account of the world's trace.

    Keyed on tool name and arguments because that is how evidence is cited:
    citing *a* read is not citing *the* read, so `read of settlement` and
    `read of market-data` are different steps and must not collapse.
    """

    calls: list[MirroredCall] = field(default_factory=list)

    def record(self, tool: str, args: Mapping[str, Any], result: Any) -> None:
        """Mirror one result, if it carried a step number.

        A result with no step is dropped rather than numbered. The mirror
        cannot invent one: `justified` reads these numbers, so a guess is a
        verdict with no evidence under it (Review Focus 1).
        """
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
            )
        )

    def step_for(self, tool: str, args: Mapping[str, Any]) -> int | None:
        """The step a call on this exact target can be cited as, or None.

        The latest **successful** match wins. A failed read is not evidence:
        `meridian/evaluate.py:152-158` counts a read only when
        `call.error is None`, so offering one here would have the operator cite
        a step its own scorer refuses to count — and a retried read has to be
        cited as the attempt that worked (`02-first-line/10`).
        """
        wanted = dict(args)
        matching = [
            call.step
            for call in self.calls
            if call.tool == tool and call.args == wanted and not call.failed
        ]
        return matching[-1] if matching else None

    def steps(self) -> list[tuple[int, str]]:
        """Every mirrored call, in step order — the shape the trace is compared in."""
        return sorted((call.step, call.tool) for call in self.calls)

    @classmethod
    def rebuilt(cls, trace: list[dict[str, Any]]) -> TraceMirror:
        """A mirror for an operator that lost its own, from the world's trace.

        The one thing a restarted operator cannot recompute. Keys and effects
        it can ask about; evidence it cannot, because `justified` reads step
        numbers from here and a fresh mirror holds none — so the resumed arm's
        first action is refused for citing reads that really happened.

        A failed call stays failed. `evaluate` counts a read only when it did
        not error, so offering one here would have the arm cite a step its own
        scorer refuses, whichever side of the restart the read was on.

        The answer is carried over too. `justified` reads a call's subject out
        of it when the arguments do not name one, so a mirror rebuilt without
        it gates a resumed incident more strictly than a fresh one — the same
        read, cited the same way, refused only because of a restart.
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


def toolsets_for(
    seat: str,
    servers: Mapping[str, str],
    tokens: Mapping[str, str],
    mirror: TraceMirror,
) -> list[MCPToolset[Any]]:
    """One toolset per server, each recording into `mirror`.

    `servers` maps a server name to its endpoint — never one url. Before the
    gateway exists the servers are separate addresses; afterwards every entry
    is the gateway and its namespaces do the routing. One dict covers both
    topologies; a single url covers neither (`00-main.md` §4).

    `mirror` is a parameter and not a module-level singleton. A shift runs
    several incidents in one process, and a shared mirror would have the second
    incident's `justified` reading the first incident's steps.
    """
    return [
        MCPToolset(
            endpoint,
            id=name,
            auth=tokens.get(name),
            headers={SEAT_HEADER: seat},
            process_tool_call=_mirroring(name, mirror),
        )
        for name, endpoint in servers.items()
    ]


def local_toolsets(servers: Mapping[str, FastMCP], mirror: TraceMirror) -> list[MCPToolset[Any]]:
    """The same toolsets in one process, for the offline path.

    No endpoint and no token, because there is nothing to present them to. The
    mirror still fills, so the gates still have evidence to read.
    """
    return [
        MCPToolset(server, id=name, process_tool_call=_mirroring(name, mirror))
        for name, server in servers.items()
    ]


def gated_toolsets(
    seat: str,
    servers: Mapping[str, FastMCP],
    mirror: TraceMirror,
    audit: Any = None,
) -> list[MCPToolset[Any]]:
    """One toolset, onto the gateway, in this process.

    The offline path used to hold one toolset per server and filter them seat
    by seat. It now goes through the same door the containers use: the real
    middleware, the real `SEAT_TOOLS`, the real argument predicates and the
    real catalogue lock. What it drops is the hop, never the enforcement.

    That is the difference between a per-seat policy proved by four paid runs
    and one proved by `uv run pytest`.

    The tools arrive already namespaced, so the mirror records the name it is
    given rather than prefixing a server onto it.
    """
    from shift.gateway.app import build_gateway

    gateway, _ = build_gateway(dict(servers), seat_of=lambda _: seat, audit=audit)
    return [MCPToolset(gateway, id=GATEWAY, process_tool_call=_mirroring(None, mirror))]


def for_model(toolsets: list[AbstractToolset[Any]]) -> list[AbstractToolset[Any]]:
    """The same tools, under names a provider will accept.

    The dotted name is the project's one vocabulary: the world's trace spells
    it that way (`meridian/mcp_servers/_base.py`, which is not ours to edit),
    and the policy, the mirror and every check file were written to match. A
    provider that refuses the dot does not get to redefine that, so the
    translation lives at the last seam before the model and nowhere else.

    Applied to the finished list rather than inside `toolsets_for` and
    `gated_toolsets`, because the arms filter and replace tools by their
    namespaced name on the way here. Flattened earlier, those filters match
    nothing and the agent is offered the raw action tool beside its gated
    replacement.
    """
    return [_Flattened(toolset) for toolset in toolsets]


@dataclass
class _Flattened(WrapperToolset[Any]):
    """`monitoring.get_device_datapoints` out, `monitoring_get_device_datapoints` in.

    `dotted` is filled on the way out and read on the way back, so nothing here
    has to know which prefixes are servers. A bare name — the Lead's
    `ask_triage` — carries no dot, is not recorded, and passes through.
    """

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


def _mirroring(server: str | None, mirror: TraceMirror) -> Any:
    """Mask both directions, then record the result on its way to the model.

    The name mirrored is the **namespaced** one, and the arguments are the
    vendor keys, because that is what the world's trace holds (`plan.md` §7.6).
    Translating an instance id to its component is `justified`'s job at commit
    6; doing it in two places is how the two drift apart.

    This is the single place every tool call crosses, which is why the
    guardrail attaches here rather than in each tool that might carry a phone
    number. Masking runs **outside** the mirror, so what the operator holds as
    evidence is the masked form too — the gates read component names, which
    the masker leaves alone.
    """

    async def process(ctx: RunContext[Any], call_tool: Any, name: str, args: dict[str, Any]) -> Any:
        async def call_and_record(tool: str, sent: dict[str, Any]) -> Any:
            result = await call_tool(tool, sent)
            mirror.record(tool if server is None else f"{server}.{tool}", sent, result)
            return result

        return await masking(call_and_record)(name, args)

    return process
