"""Resolver: acts on a cause somebody else affirmed, and remembers nothing."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel
from pydantic_ai import Agent, RunContext
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset

from meridian.agent_runtime import IncidentDeps
from shift.operator import CACHING, RETRIES
from shift.operator.approvals import Ledger
from shift.operator.client import (
    TraceMirror,
    current_mirror,
    for_model,
    gated_toolsets,
    toolsets_for,
)
from shift.operator.gates import gated
from shift.world.servers import build_local_servers

SEAT = "resolver"

# Replaced by gated tools of the same name, so there is no way to reach the
# executor without citing the trace.
GATED = frozenset({"restart_workload", "rollback_deployment"})

# One vendor tool, two canonical actions: an instance named means
# `restart_instance`, omitted means the service-wide move.
RESTART = {True: "restart_instance", False: "restart_service"}
ROLLBACK = "rollback_change"
DEPLOYMENTS = "deployments"

SYSTEM_PROMPT = """\
You act on a cause that has already been established, and on nothing else.

You are given a finding: a component, a cause, and the trace steps that support
it. Apply the narrowest remedy that addresses it — the instance rather than the
service — and cite the finding's own evidence.

You hold no memory and you do no investigation. If the finding does not support
the action you were about to take, do not take it and say why.

The same action on the same target twice is one effect, whoever asks and
however long the gap. If a tool answers `already_done`, the remedy you were
dispatched for has been carried out; confirm it rather than asking again.
"""


class Outcome(BaseModel):
    """What the Resolver hands back: what it did, and whether it holds."""

    acted: bool
    actions_taken: list[str]
    confirmed: bool
    notes: list[str]


def build_agent(model: Any) -> Agent[IncidentDeps, Outcome]:
    return Agent(
        model,
        deps_type=IncidentDeps,
        output_type=Outcome,
        system_prompt=SYSTEM_PROMPT,
        retries=RETRIES,
        model_settings=CACHING,
    )


def toolsets(
    deps: IncidentDeps,
    endpoints: dict[str, str] | None = None,
    tokens: dict[str, str] | None = None,
    mirror: TraceMirror | None = None,
) -> list[AbstractToolset[IncidentDeps]]:
    """The vendor reads, plus the two actions behind their gates."""
    mirror = mirror if mirror is not None else current_mirror()
    if endpoints is None:
        vendor = gated_toolsets(
            SEAT, build_local_servers(deps.tools, deps.memory, _team(deps)), mirror
        )
    else:
        vendor = toolsets_for(SEAT, endpoints, tokens or {}, mirror)
    readable = [toolset.filtered(_not_gated) for toolset in vendor]
    return for_model([*readable, _actions(vendor[0], mirror, Ledger())])


def _team(deps: IncidentDeps) -> str:
    """Whose notes `operations` would answer with."""
    return str(deps.identity.get("team", ""))


async def _not_gated(ctx: Any, tool: Any) -> bool:
    """Hide the raw action tools; the gated ones of the same name replace them."""
    return tool.name.rpartition(".")[2] not in GATED


def _actions(
    door: MCPToolset[Any], mirror: TraceMirror, ledger: Ledger
) -> FunctionToolset[IncidentDeps]:
    """The two action tools, each gated before the call leaves."""
    deployments = door

    async def restart_workload(
        ctx: RunContext[IncidentDeps],
        service: str,
        evidence: list[int],
        instance: str | None = None,
    ) -> dict[str, Any]:
        """Restart a workload. Give `instance` to restart one instance, or omit
        it to restart the whole service. Cite the steps that justify it."""
        return await gated(
            ctx,
            mirror,
            deployments,
            "restart_workload",
            RESTART[instance is not None],
            instance or service,
            evidence,
            {"service": service, "instance": instance},
            ledger,
            SEAT,
        )

    async def rollback_deployment(
        ctx: RunContext[IncidentDeps],
        deployment_id: str,
        evidence: list[int],
    ) -> dict[str, Any]:
        """Roll back a deployment. Cite the steps that justify it."""
        return await gated(
            ctx,
            mirror,
            deployments,
            "rollback_deployment",
            ROLLBACK,
            deployment_id,
            evidence,
            {"deployment_id": deployment_id},
            ledger,
            SEAT,
        )

    # Named the way the gateway names everything else. The model sees one
    # vocabulary: `monitoring.get_device_datapoints` to read and
    # `deployments.restart_workload` to act, rather than dotted reads beside
    # bare actions. These replace the raw tools of the same name, which
    # `_not_gated` hides.
    actions = FunctionToolset[IncidentDeps]([], id="actions")
    actions.add_function(restart_workload, name=f"{DEPLOYMENTS}.restart_workload")
    actions.add_function(rollback_deployment, name=f"{DEPLOYMENTS}.rollback_deployment")
    return actions
