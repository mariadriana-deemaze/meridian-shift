"""The pre-flight: which models a paid day reaches, and what one failing does."""

from __future__ import annotations

import pytest

from meridian import agent_runtime
from shift.duty import probe
from shift.duty.probe import main, models_needed
from shift.operator.seats import DEFAULTS


@pytest.fixture(autouse=True)
def without_a_local_dotenv(monkeypatch: pytest.MonkeyPatch) -> None:
    """`default_model` and `seat_models` read an untracked `.env`, so unstubbed these pass in CI
    and read a real machine's overrides here."""
    monkeypatch.setattr(agent_runtime, "load_dotenv", lambda *args, **rest: False)
    monkeypatch.delenv("SHIFT_MODEL", raising=False)
    for seat in DEFAULTS:
        monkeypatch.delenv(f"SHIFT_MODEL_{seat.upper()}", raising=False)


def test_a_paid_day_reaches_two_models_and_the_resolver_has_the_cheap_one() -> None:
    driving = models_needed()
    assert len(driving) == 2, driving
    assert driving[DEFAULTS["resolver"]] == ["resolver"]
    assert sorted(driving[DEFAULTS["lead"]]) == ["baseline", "lead", "triage"]


def test_the_baseline_alone_is_one_model() -> None:
    assert models_needed("baseline") == {DEFAULTS["lead"]: ["baseline"]}


def test_the_lead_is_probed_on_shift_model_and_not_on_its_seat_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`_paid_model` hands `default_model()` to `build_agent`, so a probe that read the seat map
    would clear a model the Lead never runs on."""
    monkeypatch.setenv("SHIFT_MODEL", "openai:gpt-4.1-mini")
    driving = models_needed("harness")
    assert driving["openai:gpt-4.1-mini"] == ["lead"]
    assert DEFAULTS["lead"] in driving, "Triage still follows the seat map"


def test_every_model_is_asked_once_even_when_one_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """Dedup by model so the ordinary case is two calls, and no early return: a day held up by
    two bad model ids should name both."""
    asked: list[str] = []

    def answering(model: str, prompt: str = probe.PROMPT) -> tuple[bool, str]:
        asked.append(model)
        return model != DEFAULTS["resolver"], "refused"

    monkeypatch.setattr(probe, "ask", answering)
    assert main([]) == 1
    assert sorted(asked) == sorted({DEFAULTS["lead"], DEFAULTS["resolver"]})


def test_a_clean_pre_flight_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(probe, "ask", lambda model, prompt=probe.PROMPT: (True, "1 in, 1 out"))
    assert main([]) == 0


def test_a_missing_key_stops_the_pre_flight_rather_than_being_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`require_api_key` raises `SystemExit`, which `ask` does not catch: no key is the one
    failure that no amount of reporting can work around."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY"):
        probe.ask(DEFAULTS["lead"])
