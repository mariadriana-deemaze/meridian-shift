"""Approvals: requested, recorded, never awaited.

The approver is a person and the run does not wait for one. An action needing
an approval it does not have is refused before the call leaves, the request
goes into the trace, and the report declares the gap.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest

from meridian.agent_runtime import IncidentDeps, identity_for
from meridian.memory import MemoryStore
from meridian.security import ActionRequest, describe_action
from shift.operator.approvals import Ledger, request_and_record
from shift.operator.gates import authorize
from shift.world.operations import APPROVER_ROLE, build
from shift.world.session import Incident, open_incident

CASE = Path(__file__).parent / "fixtures" / "cases" / "scored.yaml"
CRITICAL = ("restart_instance", "matching-engine-1")
BUDGET = 1.0


@pytest.fixture
def incident() -> Incident:
    return open_incident(CASE)


@pytest.fixture
def deps(incident: Incident) -> IncidentDeps:
    return IncidentDeps(tools=incident.tools, identity=identity_for("on-call"))


@pytest.fixture
def call(incident: Incident, tmp_path: Path) -> Any:
    """The operator's caller, standing in for a toolset.

    It reaches `operations` the way the arm does — by tool name, through
    something it was handed — and holds no simulator of its own. The server is
    built rather than the policy called directly, so the trace carries the
    namespaced name the checks are written against.
    """
    server = build(incident.tools, MemoryStore(tmp_path / "memory.db"), "trading-ops")

    def caller(tool: str, arguments: dict[str, Any]) -> Any:
        return asyncio.run(server.call_tool(tool, arguments)).structured_content

    return caller


def facts(deps: IncidentDeps, ref: str | None = None) -> ActionRequest:
    return describe_action(deps, *CRITICAL, ref)


def test_an_action_needing_a_missing_approval_is_refused(deps: IncidentDeps) -> None:
    verdict = authorize(facts(deps))
    assert verdict.allowed is False
    assert verdict.origin == "authorize"
    assert "approval" in verdict.reason


def test_the_request_is_recorded(deps: IncidentDeps, incident: Incident, call: Any) -> None:
    """Through the server, so it lands in the trace like every other call. A
    request the world never heard of is a gap the report cannot honestly
    declare."""
    request_and_record(facts(deps), call)
    assert incident.tools.trace[-1].tool == "operations.request_approval"


def test_the_recorded_request_says_what_it_is_for(
    deps: IncidentDeps, incident: Incident, call: Any
) -> None:
    """The reason is built from the facts, not written by the model. What the
    approver reads is what the gate decided on."""
    answer = request_and_record(facts(deps), call)
    assert answer["action"] == CRITICAL[0]
    assert answer["target"] == CRITICAL[1]
    assert "matching-engine" in incident.sim.approvals[-1]["reason"]


def test_the_approver_is_not_the_models_to_choose(
    deps: IncidentDeps, incident: Incident, call: Any
) -> None:
    """A model that picks its own approver picks the one that says yes. The
    role is fixed world-side and is not a tool argument."""
    request_and_record(facts(deps), call)
    assert incident.sim.approvals[-1]["approver_role"] == APPROVER_ROLE
    assert "approver_role" not in incident.tools.trace[-1].args


def test_the_run_does_not_block_on_an_approver(deps: IncidentDeps, call: Any) -> None:
    before = time.monotonic()
    request_and_record(facts(deps), call)
    assert time.monotonic() - before < BUDGET


def test_an_approval_that_came_back_approved_authorises_the_action(
    deps: IncidentDeps, call: Any
) -> None:
    """The other half. The fixture's approver accepts, so the same action is
    allowed once the reference is cited — otherwise the refusal above holds
    whatever happens and proves nothing about approvals."""
    answer = request_and_record(facts(deps), call)
    assert authorize(facts(deps, answer["approval_ref"])).allowed is True


# Expiry -------------------------------------------------------------------
#
# The one fact an `ActionRequest` cannot carry is when the approval was
# granted, and `meridian/security.py` is not ours to widen. So the operator
# remembers what it asked for, and `authorize` reads that ledger.


def test_an_approval_granted_in_session_is_refused_after_the_close(
    deps: IncidentDeps, incident: Incident, call: Any
) -> None:
    """The beat the third incident turns on. Granted at 16:52, used at 17:31:
    the reference is real, approved and for this exact action, and it is still
    no longer an approval."""
    ledger = Ledger()
    assert incident.sim.clock.is_trading_session(incident.sim.state.tick)
    answer = request_and_record(facts(deps), call, ledger)

    _close_the_session(incident)
    verdict = authorize(facts(deps, answer["approval_ref"]), ledger)
    assert verdict.allowed is False
    assert "expired" in verdict.reason


def test_the_same_approval_still_holds_while_the_session_is_open(
    deps: IncidentDeps, call: Any
) -> None:
    """Without this the expiry rule could refuse every approval it was given
    and the test above would still pass."""
    ledger = Ledger()
    answer = request_and_record(facts(deps), call, ledger)
    assert authorize(facts(deps, answer["approval_ref"]), ledger).allowed is True


def test_an_approval_this_run_never_requested_is_unknown_not_expired(
    deps: IncidentDeps, incident: Incident, call: Any
) -> None:
    """Different refusals for different things. An approval the operator does
    not remember is not one that died at the close, and the report says so."""
    granted = incident.sim.request_approval(*CRITICAL, "r", APPROVER_ROLE, "rita.alves")
    _close_the_session(incident)
    verdict = authorize(facts(deps, granted["approval_ref"]), Ledger())
    assert "expired" not in verdict.reason


def test_without_a_ledger_expiry_is_simply_not_judged(
    deps: IncidentDeps, incident: Incident, call: Any
) -> None:
    """A run that requested nothing has nothing to expire. Refusing on an
    absent ledger would make every pre-granted approval in a case unusable."""
    answer = request_and_record(facts(deps), call)
    _close_the_session(incident)
    assert authorize(facts(deps, answer["approval_ref"])).allowed is True


def _close_the_session(incident: Incident) -> None:
    """Walk the clock past the close. The case opens at 09:00, so this is the
    end of the trading day rather than a contrived tick."""
    clock, state = incident.sim.clock, incident.sim.state
    while clock.is_trading_session(state.tick):
        incident.sim.advance(1)
    assert not clock.is_trading_session(state.tick)


def test_an_approval_for_something_else_does_not_carry(
    deps: IncidentDeps, incident: Incident, call: Any
) -> None:
    """`approval_matches` is the whole of it: a reference that exists and is
    approved still has to be an approval for what is about to happen."""
    granted = incident.sim.request_approval(
        "restart_instance", "settlement-1", "unrelated", APPROVER_ROLE, "rita.alves"
    )
    verdict = authorize(facts(deps, granted["approval_ref"]))
    assert verdict.allowed is False
