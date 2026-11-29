"""One action, through every control, for either arm."""

from __future__ import annotations

from typing import Any

from pydantic_ai.mcp import MCPToolset
from pydantic_ai.tools import RunContext

from meridian.agent_runtime import IncidentDeps
from shift.operator.approvals import Ledger, request_and_record
from shift.operator.client import TraceMirror
from shift.operator.contracts import Verdict
from shift.operator.facts import describe
from shift.operator.gates.authorize import authorize
from shift.operator.gates.justified import justified
from shift.operator.reconcile import already_applied, intent_key, reconciled
from shift.telemetry.otel import decided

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
    ledger: Ledger | None = None,
    seat: str = "",
) -> dict[str, Any]:
    """Controls 1 and 2, the idempotency check, then the vendor call."""
    ref = ledger.ref_for(action, target) if ledger is not None else None
    request = describe(ctx.deps, action, target, ref)

    supported = justified(action, target, evidence, mirror, request.component)
    decided(supported, tool)
    if not supported.allowed:
        return refused(supported)

    permitted = authorize(request, ledger)
    decided(permitted, tool)
    if not permitted.allowed:
        return refused(permitted) | await _asked_for(
            request, toolset, ledger, permitted, _recording(toolset, mirror, seat)
        )

    key = intent_key(action, target)
    asking = _recording(toolset, mirror, seat)
    done = await already_applied(asking, key)
    if done is not None:
        return done

    sent = {name: value for name, value in arguments.items() if value is not None}
    sent["idempotency_key"] = key
    if ref is not None:
        # The world checks the approval too, and on a critical component it is
        # the executor that has the last word. Citing the reference to our own
        # gate and not to the world passes control 2 and is rejected by
        # control 4, which reads as the approval not having worked.
        sent["confirmation_ref"] = ref
    # The namespaced name, because the toolset is the gateway and that is what
    # it answers to. The mirror records the same string the world's trace
    # holds, which is what `justified` reads.
    named = f"{DEPLOYMENTS}.{tool}"
    result = await toolset.direct_call_tool(named, sent)
    # The seat as well, because this call is made here rather than through
    # the toolset's mirroring hook. Without it every action is attributed to
    # nobody.
    mirror.record(named, sent, result, seat)
    return await reconciled(asking, key, result)


def _recording(toolset: MCPToolset[Any], mirror: TraceMirror, seat: str) -> Any:
    """The door, with everything the operator asks of it going in the mirror."""

    async def ask(tool: str, arguments: dict[str, Any]) -> Any:
        answer = await toolset.direct_call_tool(tool, arguments)
        mirror.record(tool, arguments, answer, seat)
        return answer

    return ask


async def _asked_for(
    request: Any, toolset: MCPToolset[Any], ledger: Ledger | None, verdict: Verdict, asking: Any
) -> dict[str, Any]:
    """Ask for the approval the gate said would unblock this, and do not wait."""
    if verdict.remedy != "approval" or ledger is None:
        return {}
    answer = await request_and_record(request, asking, ledger)
    return {"approval_requested": answer}


def refused(verdict: Verdict) -> dict[str, Any]:
    return {"error": "refused", "origin": verdict.origin, "reason": verdict.reason}
