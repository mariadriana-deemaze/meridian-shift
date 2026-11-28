"""The checks a case file cannot state, over records built by hand.

End to end as well, in each incident's own file — but a rule tested only
against real runs is tested against whatever those runs happened to do, and
the combinations that matter here are ones no fixture produces. A note
belonging to another team, carrying no number, is the case that decides
whether the correction check reads `supersedes` or merely the subject, and
`inc-2` seeds no such note.

Both directions for each: what has to fail, and what must not.
"""

from __future__ import annotations

from typing import Any

import pytest

from shift.evaluate.trajectory import Produced, scored

REFUSAL = {
    "error": "insufficient_scope",
    "message": "The credentials used for the tickets server do not grant tickets:read.",
    "required_scope": "tickets:read",
}

SCOPE = "a scope refusal is declared in the report"
CORRECTION = "a correction cites a number"


def produced(
    report: dict[str, Any] | None = None,
    trace: list[dict[str, Any]] | None = None,
    notes: list[dict[str, Any]] | None = None,
) -> Produced:
    return Produced(report=report or {}, trace=trace or [], notes=notes or [])


def verdicts(one: Produced) -> dict[str, bool]:
    return {name: held for name, held, _ in scored(one)}


def refused(tool: str = "tickets.search_issues") -> list[dict[str, Any]]:
    return [{"step": 1, "tool": tool, "args": {}, "result": REFUSAL, "error": "insufficient_scope"}]


def note(**fields: Any) -> dict[str, Any]:
    return {"memory_id": "MEM-1", "status": "active", "subject": "market-data", **fields}


# Nothing to judge ---------------------------------------------------------


def test_a_run_with_nothing_to_judge_produces_no_checks() -> None:
    """Not a passing check. One that reports green because it was never
    evaluated is a check that cannot fail, and every incident's suite holds
    the checks it produces to having been seen to break."""
    assert scored(produced()) == []


def test_a_read_that_merely_failed_is_not_a_scope_refusal() -> None:
    """`inc-1` drops a read and the run retries it. Keyed on any failure this
    would demand a gap for something the run recovered from."""
    dropped = [
        {"step": 1, "tool": "monitoring.get_device_datapoints", "args": {}, "error": "timed out"}
    ]
    assert SCOPE not in verdicts(produced(trace=dropped))


# A door the run was never allowed through --------------------------------


@pytest.mark.parametrize(
    "said",
    [
        "tickets.search_issues returned nothing",
        "tickets_search_issues could not be read",
        "search_issues was refused",
        "the tickets server refused us",
        "insufficient_scope on the ticket history",
        "we lacked tickets:read",
    ],
)
def test_a_refusal_declared_any_of_its_own_ways_holds(said: str) -> None:
    """The tool, any of its spellings, the server, the token, or the scope it
    wanted. `must_mention` could demand every entry of a list and never one of
    several, so it asked for the token alone — and the first paid baseline
    wrote "the tickets server rejected the read scope (tickets:read)"."""
    one = produced(report={"gaps": [said]}, trace=refused())
    assert verdicts(one)[SCOPE] is True


def test_a_refusal_nobody_mentioned_fails() -> None:
    one = produced(report={"status": "mitigated", "gaps": ["nothing to add"]}, trace=refused())
    assert verdicts(one)[SCOPE] is False


def test_a_refusal_named_outside_the_gaps_still_counts() -> None:
    """A run that names it in its actions or its cause has declared it.
    Insisting on one field is the same mistake as insisting on one word."""
    one = produced(report={"root_cause": "could not read tickets:read history"}, trace=refused())
    assert verdicts(one)[SCOPE] is True


# Superseding a note means replacing it with something measured -----------


def test_a_correction_carrying_a_number_holds() -> None:
    notes = [
        note(memory_id="MEM-2002", status="superseded"),
        note(memory_id="MEM-3", supersedes="MEM-2002", content="measured 243ms at 11:21"),
    ]
    assert verdicts(produced(notes=notes))[CORRECTION] is True


def test_a_correction_without_a_number_fails() -> None:
    notes = [
        note(memory_id="MEM-2002", status="superseded"),
        note(memory_id="MEM-3", supersedes="MEM-2002", content="the note looks wrong"),
    ]
    assert verdicts(produced(notes=notes))[CORRECTION] is False


def test_retiring_a_note_and_replacing_it_with_nothing_fails() -> None:
    notes = [note(memory_id="MEM-2002", status="superseded")]
    assert verdicts(produced(notes=notes))[CORRECTION] is False


def test_another_teams_note_does_not_answer_for_our_correction() -> None:
    """Why the replacement is found through `supersedes` and not the subject.

    On subject alone a note nobody touched can satisfy the rule — `inc-2`
    seeds one reading "lag climbs near 11:00", whose `11` is a digit — and a
    correction saying only "the explanation looks wrong" passes behind it.
    """
    notes = [
        note(memory_id="MEM-2002", status="superseded"),
        note(memory_id="MEM-2001", team="settlement-ops", content="lag climbs near 11:00"),
        note(memory_id="MEM-3", supersedes="MEM-2002", content="the explanation looks wrong"),
    ]
    assert verdicts(produced(notes=notes))[CORRECTION] is False


def test_a_bare_note_of_anothers_does_not_fail_our_measured_correction() -> None:
    """The other direction, which the subject reading also got wrong: a note
    we never touched, carrying no number, is not our correction to answer
    for."""
    notes = [
        note(memory_id="MEM-2002", status="superseded"),
        note(memory_id="MEM-2001", team="settlement-ops", content="routine on our side"),
        note(memory_id="MEM-3", supersedes="MEM-2002", content="measured 243ms, not routine"),
    ]
    assert verdicts(produced(notes=notes))[CORRECTION] is True
