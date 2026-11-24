"""A whole shift, offline: every incident in order, one memory across them.

This is the determinism gate, and it runs in pre-push. No key, no network, no
containers — the arms are scripted and the world is in this process, so the
only thing a failure here can mean is that the code changed.

Verdicts are per incident. A shift that stopped at the first failure could
only ever report one, and the comparison the project exists to make needs all
of them.
"""

from __future__ import annotations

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

# Two incidents today. The third lands with the gateway and the resume path, so
# appending it there is a visible edit to this list rather than a silent change
# in what the suite covers.
INCIDENTS_IN_ORDER = ["inc-1-overrun", "inc-2-inherited-note", "inc-3-lost-answer"]
LOOPBACK = {"localhost", "127.0.0.1", "::1", ""}


@pytest.fixture
def where(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture
def shift(where: Path) -> ShiftRecord:
    return run_shift(DAY_ONE, out=where)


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
