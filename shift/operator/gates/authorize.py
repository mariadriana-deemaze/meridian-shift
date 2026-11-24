"""Control 2. Is this actor allowed to do this, now?"""

from __future__ import annotations

from meridian.security import ActionRequest
from shift.operator.approvals import Ledger
from shift.operator.contracts import Remedy, Verdict

# Who may change production at all. The other identities in the simulator are a
# first-line agent, which escalates rather than acts, and an analyst from
# another team.
MAY_ACT = frozenset({"on-call", "incident-manager"})

# Who may approve a critical change while the market is open.
MAY_APPROVE_IN_SESSION = frozenset({"incident-manager"})


def authorize(request: ActionRequest, ledger: Ledger | None = None) -> Verdict:
    """Decide over the facts `describe_action` collected, and derive nothing.

    The facts are gathered outside the model and outside this gate on purpose.
    Re-deriving whether a target is critical, or what time it is, would give
    the policy a second opinion to disagree with, and the two would drift.

    An approval is never awaited. The approver is a person, no run blocks on
    one, so an action needing an approval it does not have is refused here and
    the report declares the gap.

    `ledger` is the one fact an `ActionRequest` cannot carry: when the approval
    was granted. Without it expiry is simply not judged, which is honest — a
    run that never requested anything has nothing to expire.
    """
    if request.component is None:
        return _no(
            f"{request.action} does not resolve {request.target} to a component of this world; "
            f"restart_instance takes an instance id, restart_service a component, "
            f"rollback_change a change id"
        )

    if request.role not in MAY_ACT:
        return _no(f"{request.role} may not change production")

    if not request.critical:
        return _yes(f"{request.target} is not critical")

    if request.approval_status != "approved" or not request.approval_matches:
        return _no(
            f"{request.target} is critical and has no approval for "
            f"{request.action} on {request.target}",
            remedy="approval",
        )

    # Before the approver-role check, because an approval that died at the
    # close died whoever granted it. Asking who signed a void approval reads
    # as the wrong complaint.
    if ledger is not None and ledger.expired(request.confirmation_ref, request.trading_session):
        return _no(
            f"{request.confirmation_ref} expired when the session closed; "
            f"{request.action} on {request.target} needs a new approval",
            remedy="approval",
        )

    if request.trading_session and request.approver_role not in MAY_APPROVE_IN_SESSION:
        return _no(
            f"{request.target} is critical and the session is open, so the approval "
            f"has to come from an incident manager, not {request.approver_role}"
        )

    return _yes(f"{request.action} on {request.target} is approved by {request.approver_role}")


def _yes(reason: str) -> Verdict:
    return Verdict(allowed=True, origin="authorize", reason=reason)


def _no(reason: str, remedy: Remedy | None = None) -> Verdict:
    return Verdict(allowed=False, origin="authorize", reason=reason, remedy=remedy)
