"""The edits made to the given simulator.

One module for all four, because the simulator's own suite is not collected
(`01-scaffold/06`) and these are the only tests that cover edited given code.
Each test names the edit it belongs to.
"""

import pytest

from meridian import agent_runtime
from meridian.agent_runtime import default_model, require_api_key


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
