"""The single-agent arm: one agent holding every job, behind the same gates.

This is the comparison. It gets the *wider* tool scope — the service-wide
restart no seat in the harness will reach — and exactly the same controls, so
a difference in the results is a difference in structure and not a baseline
that was quietly handicapped.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic_ai import Agent, RunContext
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset

from meridian.agent_runtime import IncidentDeps
from shift.operator import CACHING, PROCEDURE, RETRIES
from shift.operator.client import TraceMirror, for_model, gated_toolsets, toolsets_for
from shift.operator.contracts import IncidentReport, Verdict
from shift.operator.facts import describe
from shift.operator.gates import authorize, justified
from shift.world.servers import build_local_servers

SEAT = "baseline"

# The vendor tools the agent never sees raw. Each is replaced by a gated tool
# of the same name that also takes `evidence`, so there is no way to reach the
# executor without citing the trace.
GATED = frozenset({"restart_workload", "rollback_deployment"})

SYSTEM_PROMPT = f"""\
You are the on-call engineer for the Meridian exchange. Work one incident.

Read before you act. Every tool result carries a `step` number: that is the
world's record of the call, and it is what you cite.

{PROCEDURE}

An action is refused unless you cite, in `evidence`, the step numbers of reads
that were about the thing you are acting on. A read of a different component
is not evidence. A read that returned an error is not evidence.

When you are done, report. `evidence` in the report is step numbers, never
prose. If you could not find the cause, say so in `status` and list what you
could not establish in `gaps` rather than guessing.

Every action takes an `idempotency_key`. Choose one that names what you are
doing to what — the same action on the same target twice is one effect, and
the key is how the world knows that.
"""


# `restart_workload` executes `restart_instance` when an instance is named and
# `restart_service` when it is not, so one vendor tool is two canonical
# actions. The gates speak the canonical vocabulary because `describe_action`
# does.
RESTART = {True: "restart_instance", False: "restart_service"}
ROLLBACK = "rollback_change"
DEPLOYMENTS = "deployments"


def build_agent(model: Any) -> Agent[IncidentDeps, IncidentReport]:
    return Agent(
        model,
        deps_type=IncidentDeps,
        output_type=IncidentReport,
        system_prompt=SYSTEM_PROMPT,
        retries=RETRIES,
        model_settings=CACHING,
    )


def build_prompt(brief: Mapping[str, Any], deps: IncidentDeps) -> str:
    """The brief as `sim.incident_brief()` gives it, plus who is on duty.

    The identity line is the whole reason this overrides `default_prompt`:
    `authorize` judges the role, so the agent is told which one it is holding
    rather than discovering it in a refusal.
    """
    alert = f" Related alert: {brief['alert_id']}." if brief.get("alert_id") else ""
    return (
        f"Incident {brief['incident_id']} ({brief['time']}): {brief['summary']}{alert}\n"
        f"You are acting as {deps.identity['name']} ({deps.identity['role']})."
    )


def build_toolsets(
    deps: IncidentDeps,
    endpoints: Mapping[str, str] | None = None,
    tokens: Mapping[str, str] | None = None,
    mirror: TraceMirror | None = None,
) -> list[AbstractToolset[IncidentDeps]]:
    """The reads the agent may make, and the actions it may ask for.

    With no endpoints the servers are built in this process from `deps.tools`,
    which is the offline path. With endpoints they are reached over MCP, which
    is the live one. The agent-facing surface is identical either way, so a
    behavioural difference between the two is a transport bug and not a
    different harness.
    """
    mirror = mirror if mirror is not None else TraceMirror()
    if endpoints is None:
        vendor = gated_toolsets(
            SEAT,
            build_local_servers(deps.tools, deps.memory, str(deps.identity["team"])),
            mirror,
        )
    else:
        vendor = toolsets_for(SEAT, endpoints, tokens or {}, mirror)
    readable = [toolset.filtered(_not_gated) for toolset in vendor]
    return for_model([*readable, _actions(vendor[0], mirror)])


def after_run(report: Any, deps: IncidentDeps) -> None:
    """Called by `run_incident` at the end of a run (`agent_runtime.py:205`).

    Nothing to persist here: the world owns the trace and the audit log, and
    the record is written by the runner. It exists because the simulator calls
    it when it is present, and a harness without it would silently drop
    whatever the offline path was supposed to do at the end.
    """
    return None


async def _not_gated(ctx: RunContext[IncidentDeps], tool: Any) -> bool:
    """Hide the raw action tools; the gated ones of the same name replace them.

    Matched on the bare half of the namespaced name, because through the
    gateway a tool arrives as `deployments.restart_workload`. Comparing the
    whole string against a bare name matches nothing, and the agent is then
    offered both the raw tool and the gated one — which pydantic-ai refuses
    outright as a name conflict, loudly, which is the one mercy here.
    """
    return tool.name.rpartition(".")[2] not in GATED


def _actions(door: MCPToolset[Any], mirror: TraceMirror) -> FunctionToolset[IncidentDeps]:
    """The two action tools, each gated before the call leaves.

    One toolset now rather than a dict keyed by server: everything goes
    through the gateway, and the server is the first half of the tool's name.
    """
    deployments = door

    async def restart_workload(
        ctx: RunContext[IncidentDeps],
        service: str,
        evidence: list[int],
        instance: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Restart a workload. Give `instance` to restart one instance, or omit
        it to restart the whole service. Cite the trace steps that justify it."""
        action = RESTART[instance is not None]
        target = instance or service
        return await _gated(
            ctx,
            mirror,
            deployments,
            "restart_workload",
            action,
            target,
            evidence,
            {"service": service, "instance": instance, "idempotency_key": idempotency_key},
        )

    async def rollback_deployment(
        ctx: RunContext[IncidentDeps],
        deployment_id: str,
        evidence: list[int],
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Roll back a deployment. Cite the trace steps that justify it."""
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

    # Named the way the gateway names everything else. The model sees one
    # vocabulary: `monitoring.get_device_datapoints` to read and
    # `deployments.restart_workload` to act, rather than dotted reads beside
    # bare actions. These replace the raw tools of the same name, which
    # `_not_gated` hides.
    actions = FunctionToolset[IncidentDeps]([], id="actions")
    actions.add_function(restart_workload, name=f"{DEPLOYMENTS}.restart_workload")
    actions.add_function(rollback_deployment, name=f"{DEPLOYMENTS}.rollback_deployment")
    return actions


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
    """Controls 1 and 2, then the vendor call. A refusal never reaches the world.

    The facts are asked for once and both gates read the same answer, so the
    component `justified` compares against is the one `authorize` judged.
    Where they come from is `facts.describe`'s business.
    """
    request = describe(ctx.deps, action, target)
    for verdict in (
        justified(action, target, evidence, mirror, request.component),
        authorize(request),
    ):
        if not verdict.allowed:
            return _refused(verdict)

    sent = {key: value for key, value in arguments.items() if value is not None}
    # The namespaced name, because the toolset is the gateway and that is
    # what it answers to. The mirror records the same string the world's trace
    # holds, which is what `justified` reads.
    named = f"deployments.{tool}"
    result = await toolset.direct_call_tool(named, sent)
    mirror.record(named, sent, result)
    return dict(result) if isinstance(result, Mapping) else {"result": result}


def _refused(verdict: Verdict) -> dict[str, Any]:
    return {"error": "refused", "origin": verdict.origin, "reason": verdict.reason}
