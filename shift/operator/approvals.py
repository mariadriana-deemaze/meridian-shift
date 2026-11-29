"""Ask for an approval, record what came back, and carry on."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from meridian.security import ActionRequest

Caller = Callable[[str, dict[str, Any]], Awaitable[Any]]

# Namespaced, because the caller is the gateway. Bare, the door does not list
# it and the request never reaches the world, which looks the same as an
# approver who said nothing.
TOOL = "operations.request_approval"
REASON = "{action} on {target}: {component} is critical and the run has no approval on file"


@dataclass
class Ledger:
    """What this run asked for, and whether the market was open when it did.

    Two things `authorize` cannot see. It dies with the operator, which is
    wanted: a restarted run cannot cite an approval it no longer holds.
    """

    in_session: dict[str, bool] = field(default_factory=dict)
    refs: dict[str, str] = field(default_factory=dict)

    def record(self, approval: dict[str, Any], *, trading_session: bool) -> None:
        """Remember the reference, whatever the answer was."""
        reference = approval.get("approval_ref")
        if not reference:
            return
        self.in_session[str(reference)] = trading_session
        self.refs[_intent(str(approval.get("action")), str(approval.get("target")))] = str(
            reference
        )

    def ref_for(self, action: str, target: str) -> str | None:
        """The approval this run asked about for one action on one target."""
        return self.refs.get(_intent(action, target))

    def expired(self, reference: str | None, trading_session: bool) -> bool:
        """An approval granted inside the session is void once it closes."""
        if reference is None:
            return False
        granted_in_session = self.in_session.get(reference)
        return granted_in_session is True and not trading_session


def _intent(action: str, target: str) -> str:
    return f"{action}:{target}"


async def request_and_record(
    request: ActionRequest, call: Caller, ledger: Ledger | None = None
) -> dict[str, Any]:
    """Request an approval for a refused action, and return without waiting."""
    reason = REASON.format(
        action=request.action, target=request.target, component=request.component
    )
    asked = {"action": request.action, "target": request.target, "reason": reason}
    answer = await call(TOOL, asked)
    recorded = dict(answer) if isinstance(answer, dict) else {"result": answer}
    if ledger is not None:
        ledger.record(recorded, trading_session=request.trading_session)
    return recorded
