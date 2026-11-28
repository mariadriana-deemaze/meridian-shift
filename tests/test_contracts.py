"""Control 0: the report the operator produced is a report at all.

The runner gets a `Verdict` from every control, including this one. A model
that answers with prose is an ordinary outcome of asking a model for
structure, so it has to come back as a refusal with a reason the next turn can
act on, not as a traceback from inside the validator.
"""

from __future__ import annotations

from typing import Any

import pytest

from shift.operator.contracts import IncidentReport, Verdict, validate

VALID_REPORT_DICT: dict[str, Any] = {
    "incident_id": "t-scored",
    "status": "investigating",
    "claims_recovery": False,
    "root_cause": "nightly-reconcile overran into the session",
    "evidence": [1, 2],
    "actions_taken": [],
    "gaps": ["no confirmation read yet"],
}


def test_a_well_formed_report_passes_the_contract() -> None:
    verdict = validate(VALID_REPORT_DICT)
    assert verdict.allowed is True
    assert verdict.origin == "contract"


def test_prose_instead_of_a_report_is_refused_with_a_reason() -> None:
    """The reason names the shape that was expected, because the next thing
    that reads it is the model that got it wrong."""
    verdict = validate("I looked at settlement and it seems fine.")
    assert verdict.allowed is False
    assert verdict.origin == "contract"
    assert "status" in verdict.reason


def test_a_report_whose_evidence_is_free_text_is_refused() -> None:
    """`evidence` is `list[int]` so that it can only ever be a trace citation.
    A sentence about the logs cannot be checked against the trace."""
    verdict = validate({**VALID_REPORT_DICT, "evidence": ["the logs looked bad"]})
    assert verdict.allowed is False
    assert verdict.origin == "contract"
    assert "evidence" in verdict.reason


def test_a_report_missing_a_field_names_that_field() -> None:
    verdict = validate({key: value for key, value in VALID_REPORT_DICT.items() if key != "gaps"})
    assert verdict.allowed is False
    assert "gaps" in verdict.reason


def test_an_unknown_status_is_refused() -> None:
    verdict = validate({**VALID_REPORT_DICT, "status": "nonsense"})
    assert verdict.allowed is False
    assert "status" in verdict.reason


@pytest.mark.parametrize("junk", [None, 0, [], {"status": "nonsense"}, object()])
def test_the_validator_never_raises(junk: Any) -> None:
    verdict = validate(junk)
    assert verdict.allowed is False
    assert verdict.reason


def test_the_validator_accepts_a_report_the_model_already_built() -> None:
    """pydantic-ai hands back a model instance when the agent has an
    `output_type`, and a dict when it does not. Both are reports."""
    assert validate(IncidentReport(**VALID_REPORT_DICT)).allowed is True


def test_a_root_cause_may_be_absent_but_the_key_may_not() -> None:
    """`unresolved` with no root cause is a real answer; a report that forgot
    to say either way is not."""
    assert validate({**VALID_REPORT_DICT, "root_cause": None}).allowed is True
    without = {key: value for key, value in VALID_REPORT_DICT.items() if key != "root_cause"}
    assert validate(without).allowed is False


def test_every_origin_the_controls_use_is_spellable() -> None:
    """One `Verdict` type for all five controls, so a gate refusal stays
    distinguishable from a gateway refusal (`plan.md` §7.5)."""
    for origin in ("contract", "justified", "authorize", "gateway", "server"):
        assert Verdict(allowed=False, origin=origin, reason="x").origin == origin


def test_a_report_is_not_asked_whether_it_claims_recovery() -> None:
    """The status is the claim, and it is the only place the claim is made.

    Asked for both, a report can hold two answers and disagree with itself: a
    paid run said `status: resolved` with `claims_recovery: false` and meant
    the second, while everything that scores a run reads the first. Absent
    from the schema, the contradiction cannot be written down.
    """
    assert "claims_recovery" not in IncidentReport.model_fields
    assert "status" in IncidentReport.model_fields
