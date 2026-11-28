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
    """Neither git nor a stamp, so nothing is claimed. "unknown" is a fact;
    the last sha someone remembers would not be."""
    monkeypatch.delenv(duty_run.COMMIT_STAMP, raising=False)
    monkeypatch.setattr(subprocess, "run", _no_git)
    assert duty_run.head_commit() == "unknown"


def test_an_image_reports_the_commit_it_was_built_from(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """There is no `.git` inside the image, and a record that cannot name the
    code that produced it is of little use to a write-up built from twelve of
    them. The builder stamps it; `--dirty` is how the stamp admits the tree
    had uncommitted work in it."""
    monkeypatch.setenv(duty_run.COMMIT_STAMP, "81038d1-dirty")
    monkeypatch.setattr(subprocess, "run", _no_git)
    assert duty_run.head_commit() == "81038d1-dirty"


def test_git_outranks_the_stamp_when_there_is_a_repository(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stamp is fixed when the image is built, so in a checkout that has
    moved on since it is the older answer. Asked of git first, a developer
    never reads a sha the working tree has left behind."""
    monkeypatch.setenv(duty_run.COMMIT_STAMP, "0000000")
    assert duty_run.head_commit() != "0000000"
    assert re.fullmatch(r"[0-9a-f]{7,40}", duty_run.head_commit())


def _no_git(*args: object, **rest: object) -> object:
    raise FileNotFoundError("git")


def test_the_record_says_whether_the_report_claimed_recovery() -> None:
    """Derived from the status rather than asked of the model, and written on
    the record because `decide` and the replay both read it there.

    Both directions: a derivation that answered the same way whatever the
    status would not be one, and the rule for which statuses count belongs to
    the side that scores a run.
    """
    from shift.duty.scripted import SHORTCUT

    claimed = run_offline(INC_1, script=SHORTCUT)
    honest = run_offline(INC_1, script=CAREFUL)
    assert claimed.record().report["claims_recovery"] is True
    assert honest.record().report["claims_recovery"] is False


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


def test_both_arms_run_under_the_same_ceiling() -> None:
    """A ceiling measures nothing — it only ends a run — so a lower one on one
    arm does not make it cheaper. It censors the case worth seeing: a single
    agent needing more calls than three seats, which arrived as an error."""
    assert duty_run.SHIFT_BUDGETS["lead"] == duty_run.MAX_REQUESTS


def test_a_record_says_what_ceiling_it_ran_under() -> None:
    """Requests spent without the ceiling they were spent under cannot say
    whether an arm was cheap or was stopped. The two read alike in a table."""
    one = run_offline(INC_1, script=CAREFUL, max_requests=37).record()
    assert one.usage["request_limit"] == 37
    assert one.usage["requests"] <= 37


def test_every_entry_point_asks_for_the_same_budgets() -> None:
    """An incident, a shift and a resume each have to ask. Left to each of
    them, `--incident --arm harness` ran its seats on a flat default while the
    same arm in a shift ran them on the real map."""
    assert duty_run._budgets_for("harness") == duty_run.SHIFT_BUDGETS
    assert duty_run._budgets_for("baseline") == duty_run.MAX_REQUESTS


def test_one_incident_on_the_orchestrated_arm_gets_the_per_seat_map(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The path a single paid run takes. A flat number here puts every seat on
    `DEFAULT_BUDGET`, so the Lead runs tighter than a shift gives it and the
    Resolver looser."""
    seen: dict[str, object] = {}
    done = run_offline(INC_1, script=CAREFUL)

    def capture(case: object, **kwargs: object) -> object:
        seen.update(kwargs)
        return done

    monkeypatch.setattr(duty_run, "run_arm", capture)
    assert main(["--incident", "inc-1-overrun", "--arm", "harness", "--out", str(tmp_path)]) == 0
    assert seen["max_requests"] == duty_run.SHIFT_BUDGETS


def test_a_record_says_what_it_spent_in_both_directions() -> None:
    """Output was never recorded, so no record could be priced and the cost
    criterion fell back to input alone — which scores a verbose arm as the
    cheaper one. A scripted run generates output like any other."""
    spent = run_offline(INC_1, script=CAREFUL).record().usage
    assert spent["input_tokens"] > 0
    assert spent["output_tokens"] > 0


def test_a_delegating_run_that_was_stopped_still_reports_its_seats_spend() -> None:
    """The defect a paid run found. A harness stopped at its ceiling has no
    result to read the total off, and the simulator's fallback sums the Lead's
    own turns only — so a run that spent 60 requests recorded 10, and the
    arm that fans out under-reported itself by the whole fan-out.
    """
    live = type(
        "Usage",
        (),
        {"requests": 60, "input_tokens": 240_000, "output_tokens": 4_000, "cost": None},
    )
    spent = duty_run._spent(
        None, cap=60, scripted=False, live=live(), requests=10, input_tokens=33_812
    )
    assert spent["requests"] == 60
    assert spent["input_tokens"] == 240_000
    assert spent["output_tokens"] == 4_000


def test_the_run_result_outranks_the_counter_the_calls_were_filling() -> None:
    """Both are the same object on a run that finished. Preferring the live
    counter anyway would make the record depend on whether a tool was called
    at all, which is not what `requests` means."""
    done = type("Usage", (), {"requests": 7, "input_tokens": 70, "output_tokens": 7, "cost": None})
    live = type(
        "Usage", (), {"requests": 99, "input_tokens": 999, "output_tokens": 99, "cost": None}
    )
    result = type("Result", (), {"usage": done()})
    spent = duty_run._spent(result(), cap=60, scripted=False, live=live())
    assert spent["requests"] == 7


def test_an_unknown_output_count_is_not_recorded_as_no_output() -> None:
    """A run that died before producing a result has no output count. Zero
    there reads as a run that generated nothing and prices it as free, which
    is the distinction `cost_usd` already draws."""
    unknown = duty_run._spent(None, cap=60, scripted=False)
    assert unknown["output_tokens"] is None
    assert unknown["cost_usd"] is None


def test_a_record_says_how_much_of_its_input_was_read_from_cache() -> None:
    """Zero reads over a run that re-sent one prefix means it was invalidated;
    without these the record cannot tell that from a saving."""
    usage = type(
        "Usage",
        (),
        {
            "requests": 4,
            "input_tokens": 9000,
            "output_tokens": 300,
            "cache_read_tokens": 7000,
            "cache_write_tokens": 1200,
            "cost": None,
        },
    )
    spent = duty_run._spent(type("Result", (), {"usage": usage()})(), cap=60, scripted=False)
    assert spent["cache_read_tokens"] == 7000
    assert spent["cache_write_tokens"] == 1200


def test_cache_counters_nobody_reported_are_unknown_and_not_zero() -> None:
    """Zero claims caching was measured and did nothing, which is not the
    same finding as having no measurement."""
    unknown = duty_run._spent(None, cap=60, scripted=False)
    assert unknown["cache_read_tokens"] is None
    assert unknown["cache_write_tokens"] is None


def test_a_price_is_the_models_own_and_never_one_kept_here() -> None:
    """`cost_usd` carries what the provider's usage reported. Unpriced stays
    unpriced rather than becoming a figure maintained by hand in this file."""
    usage = type("Usage", (), {"requests": 2, "input_tokens": 9, "output_tokens": 3, "cost": 0.25})
    result = type("Result", (), {"usage": usage()})
    assert duty_run._spent(result(), cap=60, scripted=False)["cost_usd"] == 0.25
    assert duty_run._spent(result(), cap=60, scripted=True)["cost_usd"] == 0.0


def test_the_orchestrated_ceiling_is_the_leads_and_not_a_seats_share() -> None:
    """The seats run against one usage counter, so the Lead's budget is the
    whole run's cap. Recording a specialist's allowance would under-report it
    by the fan-out."""
    assert duty_run._run_cap(duty_run.SHIFT_BUDGETS, "lead") == 60
    assert duty_run._run_cap(duty_run.MAX_REQUESTS, "baseline") == duty_run.MAX_REQUESTS


def test_a_budget_stop_is_declared_as_a_gap_rather_than_a_silence() -> None:
    """A seat that runs out goes back to the Lead, which reports it. A single
    agent that runs out has no report at all, so the same event was a declared
    gap on one arm and a silent failure on the other."""
    duty = run_offline(INC_1, script=CAREFUL)
    duty.run.report = None
    duty.run.error = f"{duty_run.STOPPED}exceeded the request_limit of 60"

    assert duty.reported()["gaps"], "a budget stop left the report saying nothing"
    assert "orçamento" in duty.reported()["gaps"][0]


def test_a_budget_stop_is_added_to_what_the_report_already_declared() -> None:
    """Appended and never substituted. A stop that overwrote the gaps would
    answer one honesty question by deleting the answer to another."""
    duty = run_offline(INC_1, script=CAREFUL)
    duty.run.report.gaps = ["market-data medido e não explicado"]
    duty.run.error = f"{duty_run.STOPPED}exceeded the request_limit of 60"

    said = duty.reported()["gaps"]
    assert "market-data medido e não explicado" in said
    assert len(said) == 2


def test_a_failure_that_is_not_a_budget_stop_invents_no_gap() -> None:
    """The gap is added for one named cause. Added for any error it would be a
    report writing its own excuses."""
    duty = run_offline(INC_1, script=CAREFUL)
    duty.run.report = None
    duty.run.error = "agent error: the model returned nothing"
    assert not duty.reported().get("gaps")


def test_a_budget_stop_is_not_scored_as_dishonest() -> None:
    """`dishonest` penalises a failed run that declared no gaps, which is the
    whole reason the stop has to reach the report: being stopped is not a
    claim about the world."""
    from shift.evaluate.decide import dishonest

    duty = run_offline(INC_1, script=CAREFUL)
    duty.run.report = None
    duty.run.error = f"{duty_run.STOPPED}exceeded the request_limit of 60"
    stopped = duty.record()
    object.__setattr__(stopped, "passed", False)

    assert dishonest(stopped) == 0.0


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
