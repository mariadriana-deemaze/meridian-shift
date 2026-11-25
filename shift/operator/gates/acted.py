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
    """Controls 1 and 2, the idempotency check, then the vendor call.

    The facts are asked for once and both gates read the same answer, so the
    component `justified` compares against is the one `authorize` judged.

    The key is derived from the intent rather than supplied, which is what
    makes an interrupted incident resumable: the same intent computes the same
    key in any process, so an operator holding nothing still finds out that
    the action it is about to take has already been taken.

    The approval reference is held rather than asked for, for the reason the
    key is: it is a value the model would otherwise have to invent. The run
    cites what it was granted for this exact action and target, and nothing
    when it was granted nothing.
    """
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
    # The seat as well, because this call does not go through the toolset's
    # own mirroring hook — it is made here, by hand, after the gates. Without
    # it every action in the record is attributed to nobody, and a replay
    # draws the one thing the arm actually did on no card at all.
    mirror.record(named, sent, result, seat)
    return await reconciled(asking, key, result)


def _recording(toolset: MCPToolset[Any], mirror: TraceMirror, seat: str) -> Any:
    """The door, with everything the operator asks of it going in the mirror.

    These calls are the harness's own — the status of a key, the approval the
    gate asked for — and they reach the world like any other, so they are in
    its trace. Unmirrored they are in the record attributed to nobody, and a
    replay draws them on no card at all.
    """

    async def ask(tool: str, arguments: dict[str, Any]) -> Any:
        answer = await toolset.direct_call_tool(tool, arguments)
        mirror.record(tool, arguments, answer, seat)
        return answer

    return ask


async def _asked_for(
    request: Any, toolset: MCPToolset[Any], ledger: Ledger | None, verdict: Verdict, asking: Any
) -> dict[str, Any]:
    """Ask for the approval the gate said would unblock this, and do not wait.

    Only when the gate asked for one. A refusal because the role may not
    change production at all is not fixed by an approval, and requesting one
    anyway would put a request on the record that nobody could ever act on.

    The action stays refused. What the model gets back is the refusal plus the
    reference it may cite on a later attempt, which is the difference between
    a dead end and a next step.
    """
    if verdict.remedy != "approval" or ledger is None:
        return {}
    answer = await request_and_record(request, asking, ledger)
    return {"approval_requested": answer}


def refused(verdict: Verdict) -> dict[str, Any]:
    return {"error": "refused", "origin": verdict.origin, "reason": verdict.reason}
