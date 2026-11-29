"""A shift: its incidents in order, one memory across all of them."""

from __future__ import annotations

from pathlib import Path

import pytest

from shift.duty.record import comparable
from shift.duty.run import run_arm
from shift.duty.scripted import CAREFUL
from shift.world.operations import Memory
from shift.world.session import Incident, Shift, open_incident

FIXTURE = Path(__file__).parent / "fixtures" / "shift-two" / "shift.yaml"
SUBJECT = "market-data"
NOTE = "index-rebuild runs overnight"
# What `s-first` seeds, on a subject of its own so the tests about inheriting
# nothing stay about nothing.
SEEDED = "order-gateway"
TEAM = "trading-ops"


@pytest.fixture
def shift(tmp_path: Path) -> Shift:
    """A store under `tmp_path`, so one test's notes never reach another."""
    return Shift(FIXTURE, memory_path=tmp_path / "memory.db")


def write_note(shift: Shift, content: str, subject: str = SUBJECT) -> None:
    shift.memory.add(
        kind="observation",
        subject=subject,
        content=content,
        source_type="agent",
        source_ref="step:3",
        author="rita.alves",
        team=TEAM,
        created_at="2026-11-01 08:30",
    )


def recalls(shift: Shift, incident: Incident, subject: str = SUBJECT) -> list[str]:
    """What this incident can see of the shift's memory, through the policy."""
    policy = Memory(incident.tools, shift.memory, TEAM)
    return [record["content"] for record in policy.recall_memory(subject=subject)["records"]]


def run_second(shift: Shift) -> object:
    """The second incident, worked by the careful script against the shift's own store."""
    return run_arm(
        shift.case_path("s-second"),
        model=CAREFUL,
        memory_path=shift.memory.path,
    )


def test_a_shift_opens_its_incidents_in_the_order_it_lists_them(shift: Shift) -> None:
    assert [shift.open_next().id, shift.open_next().id] == ["s-first", "s-second"]


def test_a_shift_that_has_run_out_of_incidents_says_so(shift: Shift) -> None:
    """Not a silent `None`."""
    shift.open_next()
    shift.open_next()
    with pytest.raises(StopIteration):
        shift.open_next()


def test_a_case_seeds_the_shifts_store_as_it_opens(shift: Shift) -> None:
    """How a note comes to exist at all."""
    first = shift.open_next()
    assert recalls(shift, first, SEEDED)
    assert recalls(shift, shift.open_next(), SEEDED), "the second should inherit it"


def test_seeding_the_same_case_twice_does_not_double_the_note(shift: Shift) -> None:
    """A replay re-opens the case over a restored store."""
    before = recalls(shift, shift.open_next(), SEEDED)
    shift.opened.clear()
    assert recalls(shift, shift.open_next(), SEEDED) == before


def test_a_seed_without_an_id_is_refused_when_the_case_opens(tmp_path: Path) -> None:
    """The duplicate this prevents is invisible: nothing fails, the day just ends holding two of
    every note, and a recall returns both."""
    case = tmp_path / "cases" / "bad-seed.yaml"
    case.parent.mkdir(parents=True)
    case.write_text(
        "id: bad-seed\ntitle: A case whose seed has no id\nseed: 7\n"
        'start_time: "09:00"\nwarmup_ticks: 1\n'
        "incident: {id: INC-BAD, summary: fixture}\n"
        "memory_seed:\n"
        "  - {kind: observation, subject: market-data, content: c, source_type: agent,\n"
        "     source_ref: 'step:1', author: a, team: trading-ops,\n"
        '     created_at: "2026-11-01 08:00"}\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="memory_id"):
        open_incident(case)


def test_one_memory_crosses_every_incident(shift: Shift) -> None:
    shift.open_next()
    write_note(shift, NOTE)
    second = shift.open_next()
    assert recalls(shift, second) == [NOTE]


def test_each_incident_gets_a_fresh_clock_and_state(shift: Shift) -> None:
    """The other half of the claim."""
    first = shift.open_next()
    warmup = first.sim.state.tick
    for _ in range(4):
        first.sim.advance()

    second = shift.open_next()
    assert second.sim is not first.sim
    assert first.sim.state.tick == warmup + 4
    assert second.sim.state.tick == warmup


def test_the_identity_on_duty_comes_from_the_shift(shift: Shift) -> None:
    """One shift, one actor."""
    assert shift.open_next().identity["team"] == TEAM
    assert shift.role == "on-call"


def test_a_snapshot_is_taken_after_every_incident(shift: Shift) -> None:
    shift.open_next()
    snapshot = shift.snapshot()
    assert snapshot.exists()
    assert snapshot != shift.memory.path


def test_a_snapshot_is_a_copy_and_not_a_second_name_for_the_store(shift: Shift) -> None:
    """A snapshot that aliased the live file would restore whatever the shift happened to end
    with, and every replay would agree with itself."""
    shift.open_next()
    snapshot = shift.snapshot()
    write_note(shift, "written after the snapshot")
    shift.restore(snapshot)
    assert recalls(shift, shift.open_next()) == []


def test_restoring_a_snapshot_puts_the_memory_back_as_it_was(shift: Shift) -> None:
    shift.open_next()
    write_note(shift, NOTE)
    snapshot = shift.snapshot()
    write_note(shift, "a later note that should not survive the restore")
    shift.restore(snapshot)
    assert recalls(shift, shift.open_next()) == [NOTE]


def test_an_incident_replays_from_a_snapshot_deterministically(shift: Shift) -> None:
    """Re-running one incident of a shift has to give the same answer, or a failed incident
    cannot be investigated without re-running the whole day."""
    shift.open_next()
    after_one = shift.snapshot()
    first = run_second(shift)
    shift.restore(after_one)
    second = run_second(shift)
    assert comparable(first.record()) == comparable(second.record())  # type: ignore[attr-defined]


def test_an_incident_that_inherits_nothing_still_reaches_a_verdict(shift: Shift) -> None:
    """The second incident, with an empty memory behind it, must still pass: by declaring what
    it could not establish, not by recovering silently."""
    shift.open_next()
    assert recalls(shift, shift.open_next()) == []
    run = run_second(shift)
    assert run.evaluation.passed is True  # type: ignore[attr-defined]
    assert run.report.gaps != []  # type: ignore[attr-defined]
