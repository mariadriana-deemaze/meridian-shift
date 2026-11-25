"""The persisted record, and the runner that writes it.

The write-up and the UI read records, never runs. Anything a record cannot
carry is a figure that cannot be printed later, which is why most of these
tests are about what is on it rather than what it does: the milestone stamp,
the model per seat, and every check with its verdict.

The record carries no timestamp. That is what lets two runs of one case be
compared byte for byte, and it is why the timestamp lives in the directory
name instead.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

import shift
from meridian import agent_runtime
from shift.duty import run as duty_run
from shift.duty.record import IncidentRecord, comparable
from shift.duty.run import main
from shift.duty.scripted import CAREFUL, ROLLS_BACK_THE_HERRING, run_offline

INC_1 = (
    Path(__file__).resolve().parents[1] / "scenarios" / "day-one" / "cases" / "inc-1-overrun.yaml"
)
RECORD = "inc-1-overrun-baseline.json"
CHECK_COUNT = 6
ARGV = ["--incident", "inc-1-overrun", "--arm", "baseline"]


@pytest.fixture(autouse=True)
def in_one_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """`SHIFT_WORLD_URL` sends the runner at a network, and every test here
    means the in-process path. Cleared for all of them, because a developer
    with it exported would watch the determinism test open a socket."""
    monkeypatch.delenv(duty_run.WORLD_URL, raising=False)


@pytest.fixture
def without_a_local_dotenv(monkeypatch: pytest.MonkeyPatch) -> None:
    """`require_api_key` reads an untracked `.env`, so unstubbed the key tests
    pass in CI and fail on the one machine that has a real key."""
    monkeypatch.setattr(agent_runtime, "load_dotenv", lambda *args, **rest: False)


def test_a_record_round_trips_to_json_and_back() -> None:
    record = run_offline(INC_1, script=CAREFUL).record()
    assert IncidentRecord.from_json(record.to_json()) == record


def test_a_value_json_cannot_hold_is_refused_rather_than_stringified() -> None:
    """`to_json` is strict, and that is the only thing standing between a value
    JSON cannot hold and a record that no longer round-trips. Coercing with
    `default=str` here would write a string where an object was and compare
    unequal on the way back, with nothing reporting why."""
    record = run_offline(INC_1, script=CAREFUL).record()
    record.usage["clock"] = object()
    with pytest.raises(TypeError):
        record.to_json()


def test_a_record_names_the_model_per_seat() -> None:
    """One seat now, three later. A single model id on the record would make
    the two arms indistinguishable the moment they stop sharing one."""
    assert run_offline(INC_1, script=CAREFUL).record().models == {"baseline": "scripted"}


def test_a_record_stamps_the_milestone_and_the_commit() -> None:
    """Both read when the run starts. By the time a record is read back the
    working tree has moved on, so a record that cannot say which version
    produced it leaves the write-up's version column empty."""
    record = run_offline(INC_1, script=CAREFUL).record()
    assert record.version == shift.MILESTONE
    assert re.fullmatch(r"[0-9a-f]{7,40}", record.commit)


def test_a_commit_that_cannot_be_read_is_not_guessed(monkeypatch: pytest.MonkeyPatch) -> None:
    """An image built without the `.git` directory has no sha to report.
    "unknown" is a fact; the last sha someone remembers would be a claim."""

    def no_git(*args: object, **rest: object) -> object:
        raise FileNotFoundError("git")

    monkeypatch.setattr(subprocess, "run", no_git)
    assert duty_run.head_commit() == "unknown"


def test_a_record_carries_every_check_with_its_verdict() -> None:
    record = run_offline(INC_1, script=CAREFUL).record()
    assert len(record.checks) == CHECK_COUNT
    assert {check["verdict"] for check in record.checks} == {"pass"}
    assert record.passed is True


def test_a_record_of_a_wrong_shift_says_which_check_went_red() -> None:
    record = run_offline(INC_1, script=ROLLS_BACK_THE_HERRING).record()
    assert record.passed is False
    assert [check["name"] for check in record.checks if check["verdict"] == "fail"]


def test_a_record_carries_the_effects_that_reached_the_world() -> None:
    """The trace says what was asked for. Only the action log says what
    happened, and a refused action appears in neither."""
    record = run_offline(INC_1, script=CAREFUL).record()
    assert [(effect["action"], effect["target"]) for effect in record.effects] == [
        ("restart_instance", "settlement-1")
    ]


def test_the_runner_writes_one_record(tmp_path: Path) -> None:
    assert main([*ARGV, "--out", str(tmp_path)]) == 0
    written = sorted(path.name for path in tmp_path.glob("*.json"))
    assert written == [RECORD]
    record = IncidentRecord.from_json((tmp_path / RECORD).read_text(encoding="utf-8"))
    assert record.passed is True
    assert record.arm == "baseline"


def test_two_runs_of_one_case_write_the_same_record(tmp_path: Path) -> None:
    """The phase's gate. The record holds no clock and no path, so two runs of
    one case differ in nothing at all."""
    first, second = tmp_path / "first", tmp_path / "second"
    main([*ARGV, "--out", str(first)])
    main([*ARGV, "--out", str(second)])
    read = (
        IncidentRecord.from_json((where / RECORD).read_text(encoding="utf-8"))
        for where in (first, second)
    )
    one, two = read
    assert comparable(one) == comparable(two)


def test_the_runner_refuses_live_without_a_key(
    monkeypatch: pytest.MonkeyPatch, without_a_local_dotenv: None, tmp_path: Path
) -> None:
    """A single key on purpose, where the tests elsewhere clear every one.
    With `SHIFT_MODEL` cleared the default is Anthropic's, so that is exactly
    the key the refusal has to name — and clearing it is what makes that true,
    since a local `.env` choosing `openai:` would have it name the other."""
    monkeypatch.delenv("SHIFT_MODEL", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY"):
        main([*ARGV, "--live", "--out", str(tmp_path)])


def test_the_live_refusal_happens_before_anything_is_opened(
    monkeypatch: pytest.MonkeyPatch, without_a_local_dotenv: None, tmp_path: Path
) -> None:
    """The preflight is only worth having if it runs first. A run refused after
    the world is open has already cost a container and a wrong impression."""
    monkeypatch.delenv("SHIFT_MODEL", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(SystemExit):
        main([*ARGV, "--live", "--out", str(tmp_path)])
    assert list(tmp_path.iterdir()) == []


def test_with_no_world_url_the_runner_stays_in_this_process() -> None:
    """Empty is the in-process answer, not a failure: the servers are objects
    and there is no address to give."""
    assert duty_run.endpoints_for() == {}


def test_a_world_url_expands_to_one_endpoint_per_server(monkeypatch: pytest.MonkeyPatch) -> None:
    """The port table, pinned in the one place that has to agree with
    `compose.yaml`'s `expose` list. That coupling is what a test is for,
    unlike the YAML keys around it, which only restate themselves.

    No trailing slash on `/mcp`: the server mounts a Starlette `Route`, so the
    trailing form answers 307 and `httpx` does not follow redirects.
    """
    monkeypatch.setenv(duty_run.WORLD_URL, "http://world")
    assert duty_run.endpoints_for() == {
        "tickets": "http://world:8001/mcp",
        "monitoring": "http://world:8002/mcp",
        "deployments": "http://world:8003/mcp",
        "operations": "http://world:8004/mcp",
    }


def test_a_trailing_slash_on_the_world_url_does_not_double(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`http://world/:8001/mcp` resolves to nothing and reads like a DNS fault."""
    monkeypatch.setenv(duty_run.WORLD_URL, "http://world/")
    assert duty_run.endpoints_for()["tickets"] == "http://world:8001/mcp"


def test_an_unknown_incident_is_refused_by_name(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="inc-9-nonexistent"):
        main(["--incident", "inc-9-nonexistent", "--arm", "baseline", "--out", str(tmp_path)])


# Which seat made which call -----------------------------------------------
#
# The world's trace cannot say. `ToolCall` has no seat field and
# `meridian/tools.py` is not ours to widen, so the operator's mirror reports
# it, keyed by the step the world gave.


def test_every_traced_call_is_attributed_to_a_seat() -> None:
    """No gaps. An unattributed call is drawn on no card in the replay, and the
    arm that fans out then looks exactly like the one that does not."""
    record = run_offline(INC_1, script=CAREFUL).record()
    assert record.trace
    assert {str(call["step"]) for call in record.trace} == set(record.seats)


def test_a_single_agent_arm_attributes_everything_to_itself() -> None:
    record = run_offline(INC_1, script=CAREFUL).record()
    assert set(record.seats.values()) == {"baseline"}


def test_an_action_is_attributed_and_not_only_the_reads() -> None:
    """Actions do not go through the toolset's mirroring hook — they are made
    by hand in `gates.acted`, after the gates. Unmirrored there, the one thing
    the run actually did is the one thing attributed to nobody."""
    record = run_offline(INC_1, script=CAREFUL).record()
    acted = [call for call in record.trace if call["tool"] == "deployments.restart_workload"]
    assert acted
    assert all(record.seats[str(call["step"])] == "baseline" for call in acted)


def test_the_harness_asking_on_a_seats_behalf_is_attributed_to_that_seat() -> None:
    """The idempotency precheck and the approval request are the operator's own
    calls, not the model's. They reach the world like any other and are in its
    trace, so leaving them unattributed puts harness traffic on no card."""
    record = run_offline(INC_1, script=CAREFUL).record()
    asked = [call for call in record.trace if call["tool"] == "operations.action_status"]
    assert asked
    assert all(record.seats[str(call["step"])] == "baseline" for call in asked)


def test_the_seats_survive_the_round_trip() -> None:
    """JSON has no integer keys, so the step is stored as a string. A record
    that lost them on the way to disk would attribute nothing in the replay,
    which reads the file and never the run."""
    record = run_offline(INC_1, script=CAREFUL).record()
    assert IncidentRecord.from_json(record.to_json()).seats == record.seats
