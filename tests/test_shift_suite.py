"""A whole shift, offline: every incident in order, one memory across them.

This is the determinism gate, and it runs in pre-push. No key, no network, no
containers — the arms are scripted and the world is in this process, so the
only thing a failure here can mean is that the code changed.

Verdicts are per incident. A shift that stopped at the first failure could
only ever report one, and the comparison the project exists to make needs all
of them.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest

from meridian.agent_runtime import PROVIDER_KEYS
from meridian.memory import MemoryStore
from shift.duty import run as duty_run
from shift.duty.record import ShiftRecord, comparable
from shift.duty.run import main, run_shift
from shift.duty.scripted.models import SHORTCUT

DAY_ONE = Path(__file__).resolve().parents[1] / "scenarios" / "day-one"

# Spelled out rather than read from `shift.yaml`, so appending an incident is a
# visible edit here and not a silent change in what the suite covers.
INCIDENTS_IN_ORDER = ["inc-1-overrun", "inc-2-inherited-note", "inc-3-lost-answer"]
LOOPBACK = {"localhost", "127.0.0.1", "::1", ""}


@pytest.fixture
def where(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture
def shift(where: Path) -> ShiftRecord:
    return run_shift(DAY_ONE, out=where)


@pytest.fixture
def orchestrated(where: Path) -> ShiftRecord:
    return run_shift(DAY_ONE, arm="harness", out=where / "harness")


def test_the_shift_runs_every_incident_in_order(shift: ShiftRecord) -> None:
    assert [record.incident_id for record in shift.incidents] == INCIDENTS_IN_ORDER


def test_each_incident_has_its_own_verdict(shift: ShiftRecord) -> None:
    """Scored one at a time. A single verdict for a day cannot say which
    incident went wrong, and comparing two arms needs the detail."""
    assert all(record.checks for record in shift.incidents)
    assert all(record.passed is not None for record in shift.incidents)


def test_a_failed_incident_does_not_abort_the_shift(tmp_path: Path) -> None:
    """The first incident is worked badly on purpose. The day carries on,
    because an on-call engineer does not go home after a bad call."""
    record = run_shift(DAY_ONE, out=tmp_path, scripts={"inc-1-overrun": SHORTCUT})
    assert [incident.incident_id for incident in record.incidents] == INCIDENTS_IN_ORDER
    assert record.incidents[0].passed is False
    assert record.incidents[1].passed is True


def test_the_shift_is_the_one_shift_yaml_lists(shift: ShiftRecord) -> None:
    """Spelled out rather than read from the file, so appending an incident is
    a visible edit here and not a silent change in what the suite covers."""
    assert INCIDENTS_IN_ORDER == [
        "inc-1-overrun",
        "inc-2-inherited-note",
        "inc-3-lost-answer",
    ]
    assert shift.shift_id == "day-one"


def test_one_memory_is_carried_across_the_day(shift: ShiftRecord) -> None:
    """The reason a shift is a unit of work at all. What the second incident
    corrected is in the handover; what it inherited came from the first."""
    assert shift.handover["memory"]
    subjects = {record["subject"] for record in shift.handover["memory"]}
    assert "market-data" in subjects


def test_a_snapshot_is_kept_after_every_incident(shift: ShiftRecord, where: Path) -> None:
    """One per incident, so any of them can be re-run alone against the memory
    as it stood when it opened."""
    assert len(shift.snapshots) == len(INCIDENTS_IN_ORDER)
    assert all((where / path).is_file() for path in shift.snapshots)


def test_each_snapshot_catches_a_different_moment(shift: ShiftRecord, where: Path) -> None:
    """Counting them is not enough. One file written twice is two entries in
    the list and one moment on disk, and re-running the second incident would
    then start from the memory the day *ended* with."""
    assert len(set(shift.snapshots)) == len(shift.snapshots)
    held = [len(MemoryStore(where / path).all()) for path in shift.snapshots]
    assert held[0] < held[1], "the day learnt something in between"
    assert held == sorted(held), "and never unlearnt it"


def test_a_snapshot_path_is_relative_to_the_run_directory(shift: ShiftRecord) -> None:
    """An absolute path differs between two runs of one day and breaks the
    byte comparison below, and it means nothing to a reader holding the
    directory somewhere else."""
    assert all(not Path(path).is_absolute() for path in shift.snapshots)
    assert all("\\" not in path for path in shift.snapshots)


def test_the_record_round_trips_and_holds_no_clock(shift: ShiftRecord) -> None:
    """`to_json` is strict. A `Path` in `snapshots` would raise rather than be
    quietly stringified into something that no longer reads back."""
    assert ShiftRecord.from_json(shift.to_json()) == shift


def test_running_twice_into_one_directory_is_the_same_day_twice(tmp_path: Path) -> None:
    """Not a day that inherits its own notes. The store lives in the run
    directory, so a second run would otherwise open the first one's and the
    record would hold a correction of a correction — and the command that
    writes the milestone record names an explicit directory."""
    first = run_shift(DAY_ONE, out=tmp_path)
    second = run_shift(DAY_ONE, out=tmp_path)
    assert comparable(first) == comparable(second)


def test_two_shifts_write_the_same_record(tmp_path: Path) -> None:
    """The gate. Scripted and offline, so a difference between two runs of one
    day is a difference in the code."""
    first = run_shift(DAY_ONE, out=tmp_path / "first")
    second = run_shift(DAY_ONE, out=tmp_path / "second")
    assert comparable(first) == comparable(second)


def test_the_command_line_runs_a_day_and_reports_its_verdict(tmp_path: Path) -> None:
    """`run_shift` is a function; this is the command. The pre-push hook and
    CI run the string, so the exit code and the flag spelling are what they
    depend on — and neither is reachable from `run_shift` alone."""
    assert main(["--shift", str(DAY_ONE), "--out", str(tmp_path)]) == 0
    assert (tmp_path / "day-one-baseline.json").is_file()


def test_a_bad_day_exits_non_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A hook that always exits 0 is a hook nobody should trust."""
    monkeypatch.setattr(
        duty_run, "run_shift", lambda *a, **k: ShiftRecord("day-one", "baseline", "v", "c")
    )
    assert main(["--shift", str(DAY_ONE), "--out", str(tmp_path)]) == 0

    failed = ShiftRecord("day-one", "baseline", "v", "c", incidents=[_lost()])
    monkeypatch.setattr(duty_run, "run_shift", lambda *a, **k: failed)
    assert main(["--shift", str(DAY_ONE), "--out", str(tmp_path)]) == 1


def test_asking_for_an_incident_and_a_day_at_once_is_refused() -> None:
    """One or the other. `--incident` was required, which would have made
    `--shift` unreachable."""
    with pytest.raises(SystemExit):
        main(["--incident", "inc-1-overrun", "--shift", str(DAY_ONE)])


def _lost() -> Any:
    from shift.duty.record import IncidentRecord

    return IncidentRecord("inc-1-overrun", "baseline", "v", "c", passed=False)


def test_the_suite_runs_with_no_key_no_network_no_containers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Every provider's key, not one. `getaddrinfo` rather than `socket` —
    banning the constructor outright breaks asyncio's own event loop on
    Windows, which has nothing to do with reaching a network."""
    for variable in PROVIDER_KEYS.values():
        monkeypatch.delenv(variable, raising=False)
    resolve = socket.getaddrinfo

    def forbidden(host: Any, *args: Any, **rest: Any) -> Any:
        if str(host) not in LOOPBACK:
            raise AssertionError(f"the shift suite resolved {host!r}")
        return resolve(host, *args, **rest)

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    assert run_shift(DAY_ONE, out=tmp_path).incidents


# A day somebody pays for -------------------------------------------------
#
# The deliverable promises four of them. `--shift` chose its own scripted
# models, so `--live` was parsed and ignored and the day ran scripted — which
# the record said, honestly, while not being the run anybody asked for.
#
# Nothing here spends. A scripted model stands in for the paid one, because
# what is under test is that the choice reaches the day rather than which
# provider answers.


@pytest.mark.parametrize("arm", ["baseline", "harness"])
@pytest.mark.parametrize("incident", INCIDENTS_IN_ORDER)
def test_an_incident_worked_alone_scores_as_it_does_in_the_day(
    incident: str, arm: str, tmp_path: Path
) -> None:
    """`--incident` and `--shift` pick the same script, so a case alone is the same case."""
    where = tmp_path / f"{incident}-{arm}"
    main(["--incident", incident, "--arm", arm, "--out", str(where)])
    record = json.loads((where / f"{incident}-{arm}.json").read_text(encoding="utf-8"))
    failed = [check["name"] for check in record["checks"] if check["verdict"] == "fail"]
    assert record["passed"] is True, failed


def test_a_day_is_driven_by_the_model_it_was_given(tmp_path: Path) -> None:
    """And not by the per-incident scripts a scripted day uses.

    The second incident is the tell. A scripted day hands it
    `MEASURES_AND_CORRECTS` and it passes; driven by `CAREFUL` it believes the
    note and fails, which is why the scripted day overrides it at all. Failing
    here is the assertion: it proves the override was not applied.
    """
    from shift.duty.scripted.models import CAREFUL

    day = run_shift(DAY_ONE, out=tmp_path, model=CAREFUL)
    assert [record.incident_id for record in day.incidents] == INCIDENTS_IN_ORDER
    assert day.incidents[1].passed is False, "the scripted override was still applied"


def test_a_paid_day_lets_the_seats_build_their_own_models(tmp_path: Path) -> None:
    """A scripted day drives the seats from `_seat_scripts` so the suite needs
    no key. Carried into a paid day, that would measure the scripts rather than
    the wiring — the defect this repository is a second attempt at avoiding.

    Read from inside the run, because the context is only set while one is in
    flight. The Lead reports at once and dispatches nothing, so no seat is ever
    built and no provider is reached: what is asserted is the context, not the
    outcome.
    """
    from pydantic_ai.models.function import FunctionModel

    from shift.duty.scripted.models import Run, _report
    from shift.operator import seats

    driving: list[Any] = []

    def watching(messages: list[Any], info: Any) -> Any:
        driving.append(seats._DRIVING.get())
        return _report(Run(messages))

    run_shift(DAY_ONE, arm="harness", out=tmp_path, model=FunctionModel(watching))
    assert driving, "the model it was given never ran"
    assert set(driving) == {None}, "a paid day still forced the seats to the offline scripts"


def test_a_live_shift_is_handed_a_model_rather_than_running_scripted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The flag has to reach `run_shift`, which is the whole of the defect.

    `default_model` and the key check are stood in for, so no key is read and
    no request is made; `run_shift` is replaced so no day runs at all. What is
    left is the wiring.
    """
    given: dict[str, Any] = {}

    def capture(directory: Any, **options: Any) -> ShiftRecord:
        given.update(options)
        return ShiftRecord(shift_id="day-one", arm="baseline", version="v", commit="c")

    monkeypatch.setattr(duty_run, "default_model", lambda: "test:model")
    monkeypatch.setattr(duty_run, "require_api_key", lambda model=None: None)
    monkeypatch.setattr(duty_run, "run_shift", capture)
    assert main(["--shift", str(DAY_ONE), "--live", "--out", str(tmp_path)]) == 0
    assert given["model"] == "test:model"


def test_a_shift_nobody_asked_to_pay_for_is_given_no_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other half, and the one that keeps the suite free. Without it the
    flag could be ignored in the other direction and every offline day would
    reach for a provider."""
    given: dict[str, Any] = {}

    def capture(directory: Any, **options: Any) -> ShiftRecord:
        given.update(options)
        return ShiftRecord(shift_id="day-one", arm="baseline", version="v", commit="c")

    monkeypatch.setattr(duty_run, "run_shift", capture)
    assert main(["--shift", str(DAY_ONE), "--out", str(tmp_path)]) == 0
    assert given["model"] is None


# The orchestrated arm, over the whole day ---------------------------------
#
# It had never worked one. `test_the_harness_arm_works_the_incident` covers the
# first incident and that was the whole of it: the shift runner drove the Lead
# with the baseline's script, which asks for a tool the Lead does not hold, and
# never told the seats what to run — so they reached for two paid models.


def test_the_orchestrated_arm_works_the_whole_day(orchestrated: ShiftRecord) -> None:
    """Three incidents, three verdicts, all of them passes. An arm that has
    only ever completed one incident is not an arm the comparison can use."""
    assert [record.incident_id for record in orchestrated.incidents] == INCIDENTS_IN_ORDER
    assert all(record.error is None for record in orchestrated.incidents)
    assert [record.passed for record in orchestrated.incidents] == [True, True, True]


def test_the_two_arms_reach_the_same_effects(shift: ShiftRecord, orchestrated: ShiftRecord) -> None:
    """The comparison is between structures, so the structures have to agree
    about what the day needed doing. A difference here is a difference in what
    the arms *achieved*, which is the thing being measured — and today it is
    none."""

    def effects(record: ShiftRecord) -> list[tuple[str, str]]:
        return [
            (one["action"], one["target"])
            for incident in record.incidents
            for one in incident.effects
        ]

    assert effects(shift) == effects(orchestrated)


def test_one_policy_drives_the_lead_all_day(orchestrated: ShiftRecord) -> None:
    """Not a script per incident. Three scripts would make the arm a measure
    of the scripts rather than of the wiring, which is the defect the whole
    repository is a second attempt at avoiding."""
    assert {record.models["harness"] for record in orchestrated.incidents} == {"scripted"}


def test_the_lead_rolls_a_change_back_and_restarts_an_instance(
    orchestrated: ShiftRecord,
) -> None:
    """Both chains, through delegation. The remedy follows the cause: a change
    the logs name comes out, an instance with no named change is restarted."""
    by_incident = {record.incident_id: record for record in orchestrated.incidents}
    assert [(one["action"], one["target"]) for one in by_incident["inc-1-overrun"].effects] == [
        ("restart_instance", "settlement-1")
    ]
    assert [(one["action"], one["target"]) for one in by_incident["inc-3-lost-answer"].effects] == [
        ("rollback_change", "CHG-5102")
    ]


def test_three_seats_are_told_apart_in_the_record(orchestrated: ShiftRecord) -> None:
    """The reason the replay can draw three cards. The world's trace cannot
    say which seat made a call, so an arm whose toolsets each kept a private
    mirror would persist a day attributed to nobody — and look identical to
    the arm that has one seat."""
    seats = {seat for record in orchestrated.incidents for seat in record.seats.values()}
    assert seats == {"lead", "triage", "resolver"}
    assert all(
        {str(call["step"]) for call in record.trace} == set(record.seats)
        for record in orchestrated.incidents
    )


def test_the_lead_tests_a_note_rather_than_acting_on_it(orchestrated: ShiftRecord) -> None:
    """The second incident's whole point, reached by recalling before acting.
    The baseline needs a different script for it; the Lead gets there from one
    policy because the recall comes first."""
    second = next(r for r in orchestrated.incidents if r.incident_id == "inc-2-inherited-note")
    assert second.effects == []
    assert any(call["tool"] == "operations.correct_memory" for call in second.trace)


def test_a_note_never_stops_a_change_coming_out(orchestrated: ShiftRecord) -> None:
    """The ordering that cost an afternoon. Memory crosses the day, so by the
    third incident there is a note on market-data that the shift wrote itself —
    and a Lead that checked notes first read its own correction as a reason to
    leave a job running through the close."""
    third = next(r for r in orchestrated.incidents if r.incident_id == "inc-3-lost-answer")
    assert [one["action"] for one in third.effects] == ["rollback_change"]


def test_what_triage_could_not_read_reaches_the_report(orchestrated: ShiftRecord) -> None:
    """The Lead holds no vendor tool, so it never sees the refusal itself. A
    seat that swallowed its own failed reads would leave the Lead declaring a
    day it had no gaps in."""
    third = next(r for r in orchestrated.incidents if r.incident_id == "inc-3-lost-answer")
    assert any("insufficient_scope" in gap for gap in third.report["gaps"])


def test_the_lead_dispatches_nothing_for_a_finding_triage_would_not_affirm() -> None:
    """Its own restraint, and the one branch no incident in the shift reaches —
    every one of them has a cause in somebody's logs. Asked of the policy
    directly, because a day that never produced an unaffirmed finding cannot
    tell a Lead that checks from one that does not.

    `lead.ask_triage` refuses an affirmed claim with no evidence behind it.
    This is the other half: a claim that was never affirmed at all.
    """
    from pydantic_ai.messages import (
        ModelRequest,
        ModelResponse,
        ToolCallPart,
        ToolReturnPart,
        UserPromptPart,
    )

    from shift.duty.scripted.models import Run, lead_that_works_the_shift

    unaffirmed = {
        "component": "market-data",
        "affirmed": False,
        "cause": None,
        "evidence": [],
        "gaps": ["no cause established for market-data"],
    }
    # Carried past the recall, which happens either way: the Lead tests what
    # the team believes before it acts, so the decision under test is the one
    # *after* the store came back empty.
    history = [
        ModelRequest(parts=[UserPromptPart("Incident INC-1 (09:00): something is wrong")]),
        ModelResponse(
            parts=[ToolCallPart("ask_triage", {"question": "what is wrong"}, tool_call_id="1")]
        ),
        ModelRequest(
            parts=[ToolReturnPart(tool_name="ask_triage", content=unaffirmed, tool_call_id="1")]
        ),
        ModelResponse(
            parts=[
                ToolCallPart(
                    "operations.recall_memory", {"subject": "market-data"}, tool_call_id="2"
                )
            ]
        ),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_name="operations.recall_memory",
                    content={"records": []},
                    tool_call_id="2",
                )
            ]
        ),
    ]
    decided = lead_that_works_the_shift(Run(history))
    called = [part for part in decided.parts if part.part_kind == "tool-call"]
    assert [part.tool_name for part in called] == ["final_result"]
