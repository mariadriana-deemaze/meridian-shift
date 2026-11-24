"""Ask for an approval, record what came back, and carry on.

The approver is a person. No run blocks on one, so an action needing an
approval it does not have is refused by the gate, the request goes on the
record, and the report declares the gap. A harness that waited would be a
harness that hangs for the length of somebody's lunch.

What this module is *not* is a second path to the world. `call` is the
operator's MCP caller, the same one every other tool goes through. Taking a
`MeridianTools` here would be the first crack in the boundary the design rests
on, and it would pass a hand-review because the call site looks identical.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from meridian.security import ActionRequest

Caller = Callable[[str, dict[str, Any]], Awaitable[Any]]

# Namespaced, because the caller is the gateway and that is what it answers
# to. Bare, the call is not a tool the door lists and the request never
# reaches the world — which looks exactly like an approver who said nothing.
TOOL = "operations.request_approval"
REASON = "{action} on {target}: {component} is critical and the run has no approval on file"


@dataclass
class Ledger:
    """What this run asked for, and whether the market was open when it did.

    Two things `authorize` needs and cannot see. The grant time, because
    `ActionRequest` carries the *action's* time and the approval's status but
    never when the approval was given, and `meridian/security.py` is not ours
    to widen. And the reference itself, because the model is not asked for one:
    a reference is a value it would have to invent, which is the mistake the
    idempotency key already taught. The operator asked, so the operator
    remembers.

    It dies with the operator, and that is the behaviour we want. An incident
    that restarts the operator mid-run has it come back holding nothing, so it
    cannot cite an approval it no longer remembers and has to re-establish the
    permission — which is the requirement rather than a limitation.
    """

    in_session: dict[str, bool] = field(default_factory=dict)
    refs: dict[str, str] = field(default_factory=dict)

    def record(self, approval: dict[str, Any], *, trading_session: bool) -> None:
        """Remember the reference, whatever the answer was.

        Whether it is any good is `authorize`'s to say, and it reads the
        status off the world every time. Filtering to the approved ones here
        would be a second opinion about the same fact.
        """
        reference = approval.get("approval_ref")
        if not reference:
            return
        self.in_session[str(reference)] = trading_session
        self.refs[_intent(str(approval.get("action")), str(approval.get("target")))] = str(
            reference
        )

    def ref_for(self, action: str, target: str) -> str | None:
        """The approval this run asked about for one action on one target.

        Per intent and never per action alone: an approval is valid for the
        action *and* the target it was granted for, so one keyed on the action
        would have a restart of one instance citing the approval granted for
        another.
        """
        return self.refs.get(_intent(action, target))

    def expired(self, reference: str | None, trading_session: bool) -> bool:
        """An approval granted inside the session is void once it closes.

        A reference this run never requested is unknown, not expired. The
        refusal for one of those is "no approval", which is a different thing
        and reads differently in the report.
        """
        if reference is None:
            return False
        granted_in_session = self.in_session.get(reference)
        return granted_in_session is True and not trading_session


def _intent(action: str, target: str) -> str:
    return f"{action}:{target}"


async def request_and_record(
    request: ActionRequest, call: Caller, ledger: Ledger | None = None
) -> dict[str, Any]:
    """Request an approval for a refused action, and return without waiting.

    Not waiting is the whole of it: the approver is a person, the answer the
    world has today may be none, and the action stays refused either way. What
    this buys is a request on the record and a reference the run can cite if
    it tries again.

    The reason is built from the facts rather than from the model, so what the
    approver reads is what the gate decided on.

    Async because the only real caller is: the operator's MCP toolset. A
    synchronous seam here would be a seam nothing uses.
    """
    reason = REASON.format(
        action=request.action, target=request.target, component=request.component
    )
    asked = {"action": request.action, "target": request.target, "reason": reason}
    answer = await call(TOOL, asked)
    recorded = dict(answer) if isinstance(answer, dict) else {"result": answer}
    if ledger is not None:
        ledger.record(recorded, trading_session=request.trading_session)
    return recorded
