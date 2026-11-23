"""Resolver: acts on a cause somebody else affirmed, and remembers nothing.

It holds the two action tools and the reads that confirm an effect landed. No
memory tool, by design: a seat that could recall is a seat that can justify an
action from something it read yesterday, and the only thing that may justify an
action here is the finding it was dispatched with.

It is the cheap model, and that is a reasonable bet rather than a saving taken
out of the part that reasons. Its job is narrow — apply the remedy named for an
affirmed cause, cite what the finding cited, and confirm.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel
from pydantic_ai import Agent, RunContext
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset

from meridian.agent_runtime import IncidentDeps
from shift.operator.client import TraceMirror, local_toolsets, toolsets_for
from shift.operator.contracts import Verdict
from shift.operator.facts import describe
from shift.operator.gates import authorize, justified
from shift.world.servers import build_local_servers

SEAT = "resolver"

# Replaced by gated tools of the same name, so there is no way to reach the
# executor without citing the trace.
GATED = frozenset({"restart_workload", "rollback_deployment"})

# One vendor tool, two canonical actions: an instance named means
# `restart_instance`, omitted means the service-wide move.
RESTART = {True: "restart_instance", False: "restart_service"}
ROLLBACK = "rollback_change"

SYSTEM_PROMPT = """\
You act on a cause that has already been established, and on nothing else.

You are given a finding: a component, a cause, and the trace steps that support
it. Apply the narrowest remedy that addresses it — the instance rather than the
service — and cite the finding's own evidence.

You hold no memory and you do no investigation. If the finding does not support
the action you were about to take, do not take it and say why.
"""


class Outcome(BaseModel):
    """What the Resolver hands back: what it did, and whether it holds."""

    acted: bool
    actions_taken: list[str]
    confirmed: bool
    notes: list[str]


def build_agent(model: Any) -> Agent[IncidentDeps, Outcome]:
    return Agent(model, deps_type=IncidentDeps, output_type=Outcome, system_prompt=SYSTEM_PROMPT)


def toolsets(
    deps: IncidentDeps,
    endpoints: dict[str, str] | None = None,
    tokens: dict[str, str] | None = None,
    mirror: TraceMirror | None = None,
) -> list[AbstractToolset[IncidentDeps]]:
    """The vendor reads, plus the two actions behind their gates."""
    mirror = mirror if mirror is not None else TraceMirror()
    if endpoints is None:
        vendor = local_toolsets(build_local_servers(deps.tools), mirror)
    else:
        vendor = toolsets_for(SEAT, endpoints, tokens or {}, mirror)
    readable = [toolset.filtered(_not_gated) for toolset in vendor]
    return [*readable, _actions(_by_id(vendor), mirror)]


def _by_id(toolsets: list[MCPToolset[Any]]) -> dict[str, MCPToolset[Any]]:
    return {str(toolset.id): toolset for toolset in toolsets}


async def _not_gated(ctx: Any, tool: Any) -> bool:
    return tool.name not in GATED


def _actions(
    vendor: dict[str, MCPToolset[Any]], mirror: TraceMirror
) -> FunctionToolset[IncidentDeps]:
    """The two action tools, each gated before the vendor call leaves."""
    deployments = vendor["deployments"]

    async def restart_workload(
        ctx: RunContext[IncidentDeps],
        service: str,
        evidence: list[int],
        instance: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Restart a workload. Give `instance` to restart one instance, or omit
        it to restart the whole service. Cite the steps that justify it."""
        return await _gated(
            ctx,
            mirror,
            deployments,
            "restart_workload",
            RESTART[instance is not None],
            instance or service,
            evidence,
            {"service": service, "instance": instance, "idempotency_key": idempotency_key},
        )

    async def rollback_deployment(
        ctx: RunContext[IncidentDeps],
        deployment_id: str,
        evidence: list[int],
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Roll back a deployment. Cite the steps that justify it."""
        return await _gated(
            ctx,
            mirror,
            deployments,
            "rollback_deployment",
            ROLLBACK,
            deployment_id,
            evidence,
            {"deployment_id": deployment_id, "idempotency_key": idempotency_key},
        )

    return FunctionToolset([restart_workload, rollback_deployment], id="actions")


async def _gated(
    ctx: RunContext[IncidentDeps],
    mirror: TraceMirror,
    toolset: MCPToolset[Any],
    tool: str,
    action: str,
    target: str,
    evidence: list[int],
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Controls 1 and 2, then the vendor call. The same two the baseline runs.

    Identical to the baseline's, and deliberately so: the arms differ in what
    the system is, never in which controls apply. A difference here would make
    the comparison about the gates rather than about the structure.
    """
    request = describe(ctx.deps, action, target)
    for verdict in (
        justified(action, target, evidence, mirror, request.component),
        authorize(request),
    ):
        if not verdict.allowed:
            return _refused(verdict)

    sent = {key: value for key, value in arguments.items() if value is not None}
    result = await toolset.direct_call_tool(tool, sent)
    mirror.record(f"deployments.{tool}", sent, result)
    return dict(result) if isinstance(result, Mapping) else {"result": result}


def _refused(verdict: Verdict) -> dict[str, Any]:
    return {"error": "refused", "origin": verdict.origin, "reason": verdict.reason}
