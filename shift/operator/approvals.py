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

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from meridian.security import ActionRequest

Caller = Callable[[str, dict[str, Any]], Any]

TOOL = "request_approval"
REASON = "{action} on {target}: {component} is critical and the run has no approval on file"


@dataclass
class Ledger:
    """What this run asked for, and whether the market was open when it did.

    The grant time is the one fact `authorize` needs and cannot see.
    `ActionRequest` carries the *action's* time and the approval's status,
    never when the approval was given, and `meridian/security.py` is not ours
    to widen. So the operator remembers what it requested.

    It dies with the operator, and that is the behaviour we want. An incident
    that restarts the operator mid-run has it come back holding nothing, so it
    cannot cite an approval it no longer remembers and has to re-establish the
    permission — which is the requirement rather than a limitation.
    """

    in_session: dict[str, bool] = field(default_factory=dict)

    def record(self, approval: dict[str, Any], *, trading_session: bool) -> None:
        reference = approval.get("approval_ref")
        if reference:
            self.in_session[str(reference)] = trading_session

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


def request_and_record(
    request: ActionRequest, call: Caller, ledger: Ledger | None = None
) -> dict[str, Any]:
    """Request an approval for a refused action, and return without waiting.

    The reason is built from the facts rather than from the model, so what the
    approver reads is what the gate decided on.
    """
    reason = REASON.format(
        action=request.action, target=request.target, component=request.component
    )
    answer = call(TOOL, {"action": request.action, "target": request.target, "reason": reason})
    recorded = dict(answer) if isinstance(answer, dict) else {"result": answer}
    if ledger is not None:
        ledger.record(recorded, trading_session=request.trading_session)
    return recorded
