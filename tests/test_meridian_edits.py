"""The edits made to the given simulator.

One module for all four, because the simulator's own suite is not collected
(`01-scaffold/06`) and these are the only tests that cover edited given code.
Each test names the edit it belongs to.
"""

from dataclasses import fields
from typing import Any

import pytest

from meridian import agent_runtime
from meridian.agent_runtime import default_model, require_api_key
from meridian.faults import (
    ChangeFault,
    DataFault,
    Fault,
    LinkFault,
    NoiseFault,
    ResourceFault,
    ScheduleFault,
    build_fault,
)
from meridian.scenarios import Scenario
from meridian.simulator import Simulator


@pytest.fixture(autouse=True)
def without_a_local_dotenv(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both functions call `load_dotenv()`, which reads an untracked `.env`.

    Unstubbed, `monkeypatch.delenv` is undone by whatever the author happens to
    have in that file, so the key tests pass in CI and fail locally the day a
    real key exists. The suite must not depend on a file that is not in it.
    `SHIFT_MODEL` goes with it: the same file would decide the default.
    """
    monkeypatch.setattr(agent_runtime, "load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.delenv("SHIFT_MODEL", raising=False)


def test_the_default_model_is_anthropic() -> None:
    assert default_model().startswith("anthropic:")


def test_the_default_model_is_the_lead_seat_model() -> None:
    assert default_model() == "anthropic:claude-sonnet-5"


def test_the_model_is_overridable_within_the_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHIFT_MODEL", "anthropic:claude-haiku-4-5")
    assert default_model() == "anthropic:claude-haiku-4-5"


def test_the_provider_is_overridable_too(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHIFT_MODEL", "openai:gpt-4.1-mini")
    assert default_model() == "openai:gpt-4.1-mini"


@pytest.mark.parametrize(
    ("model", "variable"),
    [("anthropic:claude-sonnet-5", "ANTHROPIC_API_KEY"), ("openai:gpt-4.1-mini", "OPENAI_API_KEY")],
)
def test_the_missing_key_named_is_the_one_the_provider_needs(
    model: str, variable: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(variable, raising=False)
    with pytest.raises(SystemExit, match=variable):
        require_api_key(model)


@pytest.mark.parametrize(
    ("model", "variable"),
    [("anthropic:claude-sonnet-5", "ANTHROPIC_API_KEY"), ("openai:gpt-4.1-mini", "OPENAI_API_KEY")],
)
def test_a_present_key_satisfies_its_own_provider(
    model: str, variable: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(variable, "not-a-real-key")
    require_api_key(model)


@pytest.mark.parametrize(
    ("model", "present", "absent"),
    [
        ("anthropic:claude-sonnet-5", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"),
        ("openai:gpt-4.1-mini", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"),
    ],
)
def test_the_other_providers_key_is_never_demanded(
    model: str, present: str, absent: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole point of the edit. A run must not fail for the absence of a key
    belonging to a provider it was never going to call."""
    monkeypatch.setenv(present, "not-a-real-key")
    monkeypatch.delenv(absent, raising=False)
    require_api_key(model)


def test_the_key_follows_the_default_when_no_model_is_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`meridian/run.py:57` calls it with no argument, so the default decides."""
    monkeypatch.setenv("SHIFT_MODEL", "openai:gpt-4.1-mini")
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-key")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    require_api_key()


def test_an_unsupported_provider_is_refused_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHIFT_MODEL", "groq:llama-3.3-70b")
    with pytest.raises(SystemExit, match="groq"):
        require_api_key()


def test_a_model_with_no_provider_is_refused_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guessing a provider for a bare model name would pick a key the author did
    not choose, which is a wrong bill rather than a wrong answer."""
    monkeypatch.setenv("SHIFT_MODEL", "claude-sonnet-5")
    with pytest.raises(SystemExit, match="SHIFT_MODEL"):
        require_api_key()


# --- Edit 2: the `schedule` fault kind ------------------------------------

SCHEDULE: dict[str, Any] = {
    "type": "schedule",
    "at": -20,
    "job": "nightly-reconcile",
    "component": "settlement",
    "instance": "settlement-1",
    "started_at": "02:00",
    "expected_end": "06:00",
    "resource": "memory",
    "start_value": 91,
    "rate": 0.4,
}

FIVE = {
    "link": LinkFault,
    "resource": ResourceFault,
    "change": ChangeFault,
    "data": DataFault,
    "noise": NoiseFault,
}

FAULT_FIELDS = ("fault_id", "kind", "at", "change_id", "until")
RESOURCE_FIELDS = (*FAULT_FIELDS, "instance", "resource", "rate", "start_value", "started")


def sim_with(fault: dict[str, Any], start_time: str = "08:40") -> Simulator:
    """A world with one fault in it and nothing else going on."""
    return Simulator(
        Scenario(
            scenario_id="t-edit-2",
            title="One fault, for edit 2",
            incident={"id": "INC-E2", "summary": "Settlement is slowing down."},
            seed=3,
            start_time=start_time,
            warmup_ticks=5,
            faults=[fault],
        )
    )


def messages(sim: Simulator, component: str) -> list[str]:
    return [line["message"] for line in sim.logs.lines if line["component"] == component]


def test_a_schedule_fault_names_the_job_and_its_window_in_the_logs() -> None:
    lines = messages(sim_with(SCHEDULE), "settlement")
    assert any("nightly-reconcile" in line for line in lines)
    assert any("06:00" in line for line in lines)


def test_a_schedule_fault_also_applies_resource_pressure() -> None:
    _, instance = sim_with(SCHEDULE).state.instance("settlement-1")
    assert instance.memory_pct >= 91


def test_a_bare_resource_fault_leaves_the_cause_unnamed() -> None:
    """The pairing is the whole reason for the kind. Pressure on its own gives
    an agent nothing to prefer over whichever change happens to be recent."""
    bare = {key: SCHEDULE[key] for key in ("at", "instance", "resource", "start_value", "rate")}
    lines = messages(sim_with({"type": "resource", **bare}), "settlement")
    assert not any("nightly-reconcile" in line for line in lines)


def test_the_overrun_is_only_claimed_once_the_window_has_passed() -> None:
    """A job inside its window is not news. Starting the world at 02:30 puts
    the shift before `expected_end`, where the only line is the announcement."""
    lines = messages(sim_with(SCHEDULE, start_time="02:30"), "settlement")
    assert any("expected to finish by 06:00" in line for line in lines)
    assert not any("still running" in line for line in lines)


def test_the_window_start_does_not_collide_with_the_applied_flag() -> None:
    """`ResourceFault.started` is the flag saying the start value has been
    applied. A scenario key of that name would set it truthy before tick one,
    and 91% would never be reached."""
    fault = build_fault(1, dict(SCHEDULE))
    assert isinstance(fault, ScheduleFault)
    assert fault.started_at == "02:00"
    assert fault.started is False


def test_the_pressure_is_applied_by_the_path_resource_faults_already_use() -> None:
    """`rules.step` dispatches on `isinstance(fault, ResourceFault)`, so the
    subclassing is what keeps `rules.py` out of this edit."""
    assert issubclass(ScheduleFault, ResourceFault)


@pytest.mark.parametrize("kind", list(FIVE))
def test_each_existing_kind_still_builds_to_its_own_class(kind: str) -> None:
    """`type(...) is`, not `isinstance`: a subclass must not satisfy this."""
    assert type(build_fault(1, {"type": kind, "at": 1})) is FIVE[kind]


def test_the_shared_fault_fields_are_unchanged() -> None:
    """The `common` dict sits above the dispatch in `build_fault`, so a field
    added to the base reaches all six kinds at once. This is what makes
    "additive" a property rather than an intention."""
    assert tuple(field.name for field in fields(Fault)) == FAULT_FIELDS
    assert tuple(field.name for field in fields(ResourceFault)) == RESOURCE_FIELDS


def test_an_unknown_fault_kind_is_still_refused_by_name() -> None:
    with pytest.raises(ValueError, match="rota"):
        build_fault(1, {"type": "rota", "at": 1})


def test_a_schedule_fault_is_silent_before_it_starts() -> None:
    """`at` is when the job becomes real. A line about a job that has not
    started yet is a line the agent will read as evidence."""
    lines = messages(sim_with({**SCHEDULE, "at": 99}), "settlement")
    assert not any("nightly-reconcile" in line for line in lines)
