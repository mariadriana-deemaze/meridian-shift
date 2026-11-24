"""One action, through every control, for either arm.

Both arms held a copy of this and a comment saying the copies were identical on
purpose: the arms differ in what the system is, never in which controls apply.
A shared function makes that true rather than asserting it — a control added to
one copy and not the other would have made the comparison about the gates.

The order is the point. Controls 1 and 2 first, so a refusal never reaches the
world; then the idempotency check, so a repeat is answered rather than applied;
then the call, with a reconcile if the answer is lost.
"""

from __future__ import annotations

from typing import Any

from pydantic_ai.mcp import MCPToolset
from pydantic_ai.tools import RunContext

from meridian.agent_runtime import IncidentDeps
from shift.operator.client import TraceMirror
from shift.operator.contracts import Verdict
from shift.operator.facts import describe
from shift.operator.gates.authorize import authorize
from shift.operator.gates.justified import justified
from shift.operator.reconcile import already_applied, intent_key, reconciled

DEPLOYMENTS = "deployments"


async def gated(
    ctx: RunContext[IncidentDeps],
    mirror: TraceMirror,
    toolset: MCPToolset[Any],
    tool: str,
    action: str,
    target: str,
    evidence: list[int],
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Controls 1 and 2, the idempotency check, then the vendor call.

    The facts are asked for once and both gates read the same answer, so the
    component `justified` compares against is the one `authorize` judged.

    The key is derived from the intent rather than supplied, which is what
    makes an interrupted incident resumable: the same intent computes the same
    key in any process, so an operator holding nothing still finds out that
    the action it is about to take has already been taken.
    """
    request = describe(ctx.deps, action, target)
    for verdict in (
        justified(action, target, evidence, mirror, request.component),
        authorize(request),
    ):
        if not verdict.allowed:
            return refused(verdict)

    key = intent_key(action, target)
    done = await already_applied(toolset.direct_call_tool, key)
    if done is not None:
        return done

    sent = {name: value for name, value in arguments.items() if value is not None}
    sent["idempotency_key"] = key
    # The namespaced name, because the toolset is the gateway and that is what
    # it answers to. The mirror records the same string the world's trace
    # holds, which is what `justified` reads.
    named = f"{DEPLOYMENTS}.{tool}"
    result = await toolset.direct_call_tool(named, sent)
    mirror.record(named, sent, result)
    return await reconciled(toolset.direct_call_tool, key, result)


def refused(verdict: Verdict) -> dict[str, Any]:
    return {"error": "refused", "origin": verdict.origin, "reason": verdict.reason}
