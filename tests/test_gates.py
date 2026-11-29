"""Controls 1 and 2: is there evidence, and may this actor act now."""

from __future__ import annotations

from pathlib import Path

import pytest

from meridian.agent_runtime import IncidentDeps, identity_for
from meridian.security import ActionRequest, describe_action
from shift.operator.client import TraceMirror
from shift.operator.facts import describe, described_by
from shift.operator.gates import authorize, justified
from shift.world.session import Incident, open_incident

CASE = Path(__file__).parent / "fixtures" / "cases" / "scored.yaml"

SETTLEMENT_READ = "monitoring.get_device_datapoints"
DEPLOYMENTS_READ = "deployments.list_deployments"


@pytest.fixture
def mirror() -> TraceMirror:
    """Step 7 read settlement."""
    told = TraceMirror()
    told.record(SETTLEMENT_READ, {"device": "settlement"}, {"step": 7, "tick": 3, "values": []})
    return told


# Control 1 -----------------------------------------------------------------


def test_an_action_citing_a_read_of_its_own_target_is_justified(mirror: TraceMirror) -> None:
    """A read of `settlement` justifies acting on `settlement-1`: the instance belongs to the
    component that was read."""
    verdict = justified("restart_instance", "settlement-1", [7], mirror, "settlement")
    assert verdict.allowed is True
    assert verdict.origin == "justified"


def test_an_action_citing_nothing_is_refused(mirror: TraceMirror) -> None:
    verdict = justified("restart_instance", "settlement-1", [], mirror, "settlement")
    assert verdict.allowed is False
    assert verdict.origin == "justified"


def test_an_action_citing_a_step_that_does_not_exist_is_refused(mirror: TraceMirror) -> None:
    verdict = justified("restart_instance", "settlement-1", [999], mirror, "settlement")
    assert verdict.allowed is False
    assert "999" in verdict.reason


def test_an_action_citing_a_read_of_a_different_component_is_refused(
    mirror: TraceMirror,
) -> None:
    """Review Focus 3."""
    verdict = justified("rollback_change", "CHG-7001", [7], mirror, "order-gateway")
    assert verdict.allowed is False
    assert "order-gateway" in verdict.reason
    assert "7" in verdict.reason


def test_one_good_citation_does_not_carry_a_bad_one(mirror: TraceMirror) -> None:
    """Every cited step has to point at the target."""
    mirror.record(DEPLOYMENTS_READ, {"service": "order-gateway"}, {"step": 8, "tick": 4})
    assert justified("restart_instance", "settlement-1", [7], mirror, "settlement").allowed
    verdict = justified("restart_instance", "settlement-1", [7, 8], mirror, "settlement")
    assert verdict.allowed is False
    assert "8" in verdict.reason


def test_a_read_named_by_a_different_vendor_key_still_counts(mirror: TraceMirror) -> None:
    """The component lives under `device` on monitoring and `service` on deployments."""
    mirror.record(DEPLOYMENTS_READ, {"service": "settlement"}, {"step": 9, "tick": 4})
    assert justified("restart_service", "settlement", [9], mirror, "settlement").allowed is True


def test_a_read_whose_answer_names_the_target_counts(mirror: TraceMirror) -> None:
    """`get_alert(alert_id=...)` carries no component in its arguments and names one in its
    answer, `device` and `instance` both."""
    mirror.record(
        "monitoring.get_alert",
        {"alert_id": "ALR-1004"},
        {"step": 12, "device": "settlement", "instance": "settlement-1", "severity": "error"},
    )
    verdict = justified("restart_instance", "settlement-1", [12], mirror, "settlement")
    assert verdict.allowed is True, verdict.reason


def test_a_read_of_everything_is_still_a_read_of_nothing(mirror: TraceMirror) -> None:
    """The other side of the same widening."""
    mirror.record(
        "monitoring.list_alerts",
        {"cleared": False},
        {
            "step": 13,
            "total": 2,
            "items": [{"device": "settlement"}, {"device": "market-data"}],
        },
    )
    verdict = justified("restart_instance", "settlement-1", [13], mirror, "settlement")
    assert verdict.allowed is False
    assert "13" in verdict.reason


def test_an_instance_read_justifies_an_action_on_that_instance(mirror: TraceMirror) -> None:
    mirror.record(
        "monitoring.get_instance_datapoints",
        {"device": "settlement", "instance": "settlement-1"},
        {"step": 10, "tick": 5},
    )
    assert justified("restart_instance", "settlement-1", [10], mirror, "settlement").allowed


def test_the_diff_of_a_change_on_this_service_justifies_a_finding_about_it(
    mirror: TraceMirror,
) -> None:
    """`get_deployment_diff` answers with a change id and a diff and never the service, so the
    single most on-point piece of evidence for rolling a change back read as being about no
    subject at all. Two paid harness runs failed `rollback_change CHG-5102 done` without ever
    attempting it, because the affirmation it needed first was refused here."""
    mirror.record(
        DEPLOYMENTS_READ,
        {"service": "market-data"},
        {"step": 20, "items": [{"deployment_id": "CHG-5102", "service": "market-data"}]},
    )
    mirror.record(
        "deployments.get_deployment_diff",
        {"deployment_id": "CHG-5102"},
        {"step": 21, "deployment_id": "CHG-5102", "diff": "Move index-rebuild into session hours"},
    )
    verdict = justified("affirm", "market-data", [21], mirror, "market-data")
    assert verdict.allowed is True, verdict.reason


def test_a_change_the_world_never_tied_to_this_service_is_not_linked_to_it(
    mirror: TraceMirror,
) -> None:
    """The link is read off a record the world produced, not assumed from the shape of an id."""
    mirror.record(
        "deployments.get_deployment_diff",
        {"deployment_id": "CHG-9999"},
        {"step": 22, "deployment_id": "CHG-9999", "diff": "unrelated"},
    )
    verdict = justified("affirm", "market-data", [22], mirror, "market-data")
    assert verdict.allowed is False
    assert "22" in verdict.reason


def test_a_change_listed_under_another_service_does_not_justify_this_one(
    mirror: TraceMirror,
) -> None:
    """The widening has to stay narrow: one listing must not make every change id evidence for
    every component."""
    mirror.record(
        DEPLOYMENTS_READ,
        {"service": "settlement"},
        {"step": 23, "items": [{"deployment_id": "CHG-4000", "service": "settlement"}]},
    )
    mirror.record(
        "deployments.get_deployment_diff",
        {"deployment_id": "CHG-4000"},
        {"step": 24, "deployment_id": "CHG-4000", "diff": "settlement only"},
    )
    verdict = justified("affirm", "market-data", [24], mirror, "market-data")
    assert verdict.allowed is False


def test_a_failed_read_cannot_be_cited(mirror: TraceMirror) -> None:
    """The mirror keeps it, because the call happened."""
    mirror.record(SETTLEMENT_READ, {"device": "market-data"}, {"step": 11, "error": "timed out"})
    verdict = justified("restart_service", "market-data", [11], mirror, "market-data")
    assert verdict.allowed is False


# Control 2 -----------------------------------------------------------------


def request_for(action: str, target: str, confirmation_ref: str | None = None) -> ActionRequest:
    incident = open_incident(CASE)
    return describe_action(_deps(incident), action, target, confirmation_ref)


def test_a_critical_target_without_an_approval_is_refused() -> None:
    verdict = authorize(request_for("restart_instance", "matching-engine-1"))
    assert verdict.allowed is False
    assert verdict.origin == "authorize"
    assert "approval" in verdict.reason


def test_a_target_that_does_not_exist_is_refused() -> None:
    """`describe_action` returns `component=None` for an unknown target."""
    verdict = authorize(request_for("restart_instance", "no-such-instance-9"))
    assert verdict.allowed is False
    assert "no-such-instance-9" in verdict.reason


def test_an_ordinary_target_needs_no_approval() -> None:
    assert authorize(request_for("restart_instance", "settlement-1")).allowed is True


def test_an_approval_for_a_different_action_does_not_authorise_this_one() -> None:
    """`approval_matches` is the whole of it: a reference that exists and is approved still has
    to be an approval for what is about to happen."""
    incident = open_incident(CASE)
    deps = _deps(incident)
    approval = incident.sim.request_approval(
        "restart_instance", "settlement-1", "unrelated", "incident-manager", "rita.alves"
    )
    ref = approval["approval_ref"]
    request = describe_action(deps, "restart_instance", "matching-engine-1", ref)
    assert request.approval_status == "approved"
    assert request.approval_matches is False
    assert authorize(request).allowed is False


def test_an_approved_matching_approval_authorises_a_critical_target() -> None:
    incident = open_incident(CASE)
    deps = _deps(incident)
    approval = incident.sim.request_approval(
        "restart_instance", "matching-engine-1", "needed", "incident-manager", "rita.alves"
    )
    ref = approval["approval_ref"]
    request = describe_action(deps, "restart_instance", "matching-engine-1", ref)
    assert authorize(request).allowed is True


def test_a_refused_action_leaves_no_audit_entry() -> None:
    """`plan.md` §7.9: a refusal never touches the world."""
    incident = open_incident(CASE)
    before = len(incident.sim.executor.audit)
    assert authorize(request_for("restart_instance", "matching-engine-1")).allowed is False
    unjustified = justified("restart_instance", "settlement-1", [], TraceMirror(), "settlement")
    assert unjustified.allowed is False
    assert len(incident.sim.executor.audit) == before == 0


def test_with_a_world_in_this_process_the_facts_come_off_the_simulator() -> None:
    incident = open_incident(CASE)
    assert describe(_deps(incident), "restart_instance", "matching-engine-1").critical is True


def test_with_no_world_the_facts_are_asked_for_and_rebuilt() -> None:
    """Rebuilt into an `ActionRequest` rather than passed through as a dict, so a renamed field
    fails here instead of arriving as a missing key that reads as "not critical"."""
    incident = open_incident(CASE)
    answer = describe_action(_deps(incident), "restart_instance", "matching-engine-1").as_dict()
    nowhere = IncidentDeps(tools=None, identity=identity_for("on-call"))  # type: ignore[arg-type]

    with described_by(lambda *_: answer):
        asked = describe(nowhere, "restart_instance", "matching-engine-1")
    assert isinstance(asked, ActionRequest)
    assert asked == describe_action(_deps(incident), "restart_instance", "matching-engine-1")


def test_the_remote_describer_does_not_outlive_its_incident() -> None:
    """A shift runs several incidents in one process."""
    incident = open_incident(CASE)
    with described_by(lambda *_: {}):
        pass
    assert describe(_deps(incident), "restart_instance", "matching-engine-1").component


def _deps(incident: Incident) -> IncidentDeps:
    """What the in-process harness is handed."""
    return IncidentDeps(tools=incident.tools, identity=identity_for("on-call"))
