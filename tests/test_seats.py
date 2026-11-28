"""Three seats, and what each one cannot do.

The split is the argument. A seat that could both conclude and act can talk
itself into acting, and no amount of prompting makes that structural — so
these tests are mostly about absent tools rather than present ones.

Two controls stand between a Triage finding and a Resolver: control 0 asks
whether it is a finding at all, control 1 asks whether the evidence is about
the thing being named. A claim that fails either never reaches a seat that
could act on it.
"""

from __future__ import annotations

import asyncio
import re
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from meridian.agent_runtime import IncidentDeps, identity_for, open_memory
from shift import operator
from shift.duty.scripted import run_offline
from shift.duty.scripted.models import (
    LEAD_THAT_DISPATCHES,
    RESOLVER_APPLIES,
    TRIAGE_AFFIRMS_WITHOUT_EVIDENCE,
    TRIAGE_READS_AND_AFFIRMS,
    TRIAGE_RETURNS_PROSE,
)
from shift.operator import baseline, harness
from shift.operator.contracts.report import MITIGATED_MEANS
from shift.operator.seats import (
    DEFAULTS,
    SEATS,
    lead,
    require_seat_keys,
    resolver,
    seat_models,
    triage,
)
from shift.world.session import open_incident

INC_1 = Path(__file__).resolve().parents[1] / "scenarios" / "day-one" / "cases"
INC_1 = INC_1 / "inc-1-overrun.yaml"

ACTION_TOOLS = {"deployments_restart_workload", "deployments_rollback_deployment"}
MEMORY_TOOLS = {"operations_recall_memory", "operations_correct_memory"}
RUNBOOK_TOOLS = {"operations_list_runbooks", "operations_read_runbook"}
VENDOR = ("tickets_", "monitoring_", "deployments_")


# The deps the capture runs against. A list so the helper can reach the
# fixture's value without every test threading it through.
_DEPS: list[Any] = [None]


@pytest.fixture
def deps() -> IncidentDeps:
    incident = open_incident(INC_1)
    built = IncidentDeps(incident.tools, open_memory([], None), identity_for("on-call"))
    _DEPS[0] = built
    return built


@pytest.fixture(autouse=True)
def without_seat_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """A developer with `SHIFT_MODEL_RESOLVER` exported would otherwise see
    the model tests pass or fail on their shell rather than on the code."""
    for seat in SEATS:
        monkeypatch.delenv(f"SHIFT_MODEL_{seat.upper()}", raising=False)


def offered(seat: Any, toolsets: list[Any]) -> set[str]:
    """Every tool this seat is actually offered, by the name the model sees.

    Through a real agent run with a capturing model, which is the only way to
    get the answer: an MCP toolset lists its tools over a live session, so
    asking it directly outside a run returns nothing. A helper that swallowed
    that and returned an empty set would make every "holds no such tool" test
    below pass without checking anything.
    """
    seen: list[str] = []

    def capture(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.extend(tool.name for tool in info.function_tools)
        return ModelResponse(parts=[TextPart("stop")])

    agent = seat.build_agent(FunctionModel(capture))
    with suppress(Exception):
        asyncio.run(agent.run("list", deps=_DEPS[0], toolsets=toolsets))
    assert seen, "the capture never ran, so this proves nothing"
    return set(seen)


def schemas(seat: Any, toolsets: list[Any]) -> dict[str, Any]:
    """The argument schema of every tool this seat offers, as the model sees it.

    Captured the same way `offered` captures the names, because a schema a
    toolset holds outside a run is not the one the provider is sent.
    """
    seen: dict[str, Any] = {}

    def capture(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.update({tool.name: tool.parameters_json_schema for tool in info.function_tools})
        return ModelResponse(parts=[TextPart("stop")])

    agent = seat.build_agent(FunctionModel(capture))
    with suppress(Exception):
        asyncio.run(agent.run("list", deps=_DEPS[0], toolsets=toolsets))
    assert seen, "the capture never ran, so this proves nothing"
    return seen


# The name every provider will accept ------------------------------------

# Anthropic's own constraint on a tool name, verbatim. A dot is outside it, and
# the project's one vocabulary is dotted, so the arms flatten the separator on
# the way to the model. Pinned here because nothing offline could see it break:
# a scripted model accepts any name, so the whole suite passed while every paid
# run died with a 400 on its first request, before spending a token.
PROVIDER_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,128}$")


@pytest.mark.parametrize("seat", ["lead", "triage", "resolver", "baseline"])
def test_every_name_a_seat_offers_is_one_a_provider_accepts(deps: IncidentDeps, seat: str) -> None:
    surface = {
        "lead": lambda: offered(harness, harness.build_toolsets(deps)),
        "triage": lambda: offered(triage, triage.toolsets(deps)),
        "resolver": lambda: offered(resolver, resolver.toolsets(deps)),
        "baseline": lambda: offered(baseline, baseline.build_toolsets(deps)),
    }[seat]()
    rejected = sorted(name for name in surface if not PROVIDER_NAME.match(name))
    assert not rejected, f"{seat} offers names no provider accepts: {rejected}"


# What a request costs, as opposed to what it spends ----------------------


def _silent() -> FunctionModel:
    """Any model will do — `model_settings` does not depend on which."""
    return FunctionModel(lambda messages, info: ModelResponse(parts=[TextPart("stop")]))


def test_every_seat_and_the_baseline_cache_identically() -> None:
    """Caching changes what a token costs, never how many are spent, so
    `input_tokens` on a record is the same either way and only `cost_usd`
    moves. One arm cached and the other not would make the cost criterion a
    comparison of billing rather than of structure — which is the thing the
    comparison exists to measure.

    Asked of the built agents rather than of the constant, because a constant
    nobody passes saves nothing.
    """
    settings = {
        seat: dict(seat_module.build_agent(_silent()).model_settings or {})
        for seat, seat_module in (
            ("lead", harness),
            ("triage", triage),
            ("resolver", resolver),
            ("baseline", baseline),
        )
    }
    assert all(one == settings["baseline"] for one in settings.values()), settings
    assert settings["baseline"] == dict(operator.CACHING), "the agents drifted from the constant"


def test_both_arms_are_told_what_the_one_ambiguous_status_means() -> None:
    """`mitigated` is the only one of the four a model cannot read off its own
    run, and the checks have always read it one way while nothing told the
    model which. Both arms or neither: a vocabulary handed to one of them is a
    difference in what they were asked rather than in what they are.

    A clause and not a glossary, which is the form the course uses for the
    same job — `status (resolved only if remediation read healthy metrics)`.
    """
    assert MITIGATED_MEANS in lead.SYSTEM_PROMPT
    assert MITIGATED_MEANS in baseline.SYSTEM_PROMPT


def test_the_cached_prefix_is_the_tools_the_prompt_and_the_conversation() -> None:
    """Three breakpoints, inside Anthropic's limit of four. `anthropic_cache`
    and not `anthropic_cache_messages`: the latter is the fallback for gateways
    that cannot take the top-level parameter, and pydantic-ai raises when both
    are set."""
    assert dict(operator.CACHING) == {
        "anthropic_cache_tool_definitions": True,
        "anthropic_cache_instructions": True,
        "anthropic_cache": True,
    }


# What each seat holds ----------------------------------------------------


def test_the_lead_holds_memory_procedure_outbound_and_its_delegations(
    deps: IncidentDeps,
) -> None:
    assert offered(harness, harness.build_toolsets(deps)) == MEMORY_TOOLS | RUNBOOK_TOOLS | {
        "operations_send_message",
        "ask_triage",
        "dispatch_resolver",
    }


def test_a_dispatch_names_its_action_from_a_closed_set(deps: IncidentDeps) -> None:
    """The schema carries the vocabulary, so the Lead cannot invent an action.

    `describe_action` resolves a component for these three names and no others,
    so a fourth arrives at `authorize` as a target that names nothing — which
    reads in the record as the world denying an instance that exists. On a paid
    run the Lead guessed six times. The baseline reaches the same actions
    through a vendor tool whose schema spells its arguments out, so declaring
    them here is parity rather than help.
    """
    schema = schemas(harness, harness.build_toolsets(deps))["dispatch_resolver"]
    assert set(schema["properties"]["action"]["enum"]) == {
        "restart_instance",
        "restart_service",
        "rollback_change",
    }


def test_the_lead_reaches_no_vendor_server(deps: IncidentDeps) -> None:
    """Everything it knows it was told, and everything it did was done by
    somebody else. A single vendor read here would make that false."""
    names = offered(harness, harness.build_toolsets(deps))
    assert not any(name.startswith(VENDOR) for name in names)
    assert not names & ACTION_TOOLS


def test_triage_holds_no_action_tool(deps: IncidentDeps) -> None:
    assert not offered(triage, triage.toolsets(deps)) & ACTION_TOOLS


def test_triage_holds_no_write_tool_at_all(deps: IncidentDeps) -> None:
    """Not only the two that change infrastructure. Commenting on a ticket or
    acknowledging an alert is a write, and a seat that only reads does not do
    them either."""
    # Split on the first separator, not the last: the model is offered
    # `monitoring_get_device_datapoints`, and `rpartition` on that returns the
    # whole string, which matches no bare name and passes whatever is offered.
    bare = {name.partition("_")[2] for name in offered(triage, triage.toolsets(deps))}
    assert not bare & triage.WRITE_TOOLS


def test_triage_can_still_read(deps: IncidentDeps) -> None:
    """The other half. A filter that removed everything would pass the two
    tests above and leave the seat useless."""
    assert "monitoring_get_device_datapoints" in offered(triage, triage.toolsets(deps))


def test_the_resolver_holds_no_memory_tool(deps: IncidentDeps) -> None:
    """A seat that could recall is a seat that can justify an action from
    something it read yesterday. The only thing that may justify an action
    here is the finding it was dispatched with."""
    assert not offered(resolver, resolver.toolsets(deps)) & MEMORY_TOOLS


def test_the_resolver_holds_the_actions_and_the_reads_that_confirm_them(
    deps: IncidentDeps,
) -> None:
    names = offered(resolver, resolver.toolsets(deps))
    assert names >= ACTION_TOOLS
    assert "monitoring_get_device_datapoints" in names


# The seat models ---------------------------------------------------------


def test_the_resolver_is_the_cheap_model_and_the_others_are_not() -> None:
    models = seat_models()
    assert models["lead"] == models["triage"] != models["resolver"]


def test_a_seat_model_is_overridable_on_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    """Per seat, so one variable cannot silently discard the cheap Resolver."""
    monkeypatch.setenv("SHIFT_MODEL_RESOLVER", "openai:gpt-4.1-mini")
    monkeypatch.setenv("SHIFT_MODEL", "anthropic:claude-opus-4-5")
    models = seat_models()
    assert models["resolver"] == "openai:gpt-4.1-mini"
    assert models["lead"] == DEFAULTS["lead"], "SHIFT_MODEL is the baseline's, not the seats'"


def test_the_preflight_demands_every_providers_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two providers across three seats needs two keys, and the run has to be
    refused before the Lead's requests are paid for rather than at dispatch."""
    from meridian import agent_runtime

    monkeypatch.setattr(agent_runtime, "load_dotenv", lambda *a, **k: False)
    monkeypatch.setenv("SHIFT_MODEL_RESOLVER", "openai:gpt-4.1-mini")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="OPENAI_API_KEY"):
        require_seat_keys()


def test_one_provider_across_three_seats_is_one_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deduplicated by model, so the ordinary case does not demand the same
    key three times and report it three times."""
    from meridian import agent_runtime

    asked: list[str] = []
    monkeypatch.setattr(agent_runtime, "load_dotenv", lambda *a, **k: False)
    monkeypatch.setattr("shift.operator.seats.require_api_key", lambda model: asked.append(model))
    require_seat_keys()
    assert len(asked) == len(set(asked)) == 2, "two distinct models, two checks"


# The harness contract ----------------------------------------------------


def test_the_harness_exposes_what_the_runner_loads() -> None:
    for name in ("build_agent", "build_prompt", "build_toolsets", "after_run", "SEAT"):
        assert hasattr(harness, name), name
    assert harness.SEAT == "lead"


def test_the_prompt_is_word_for_word_the_baselines(deps: IncidentDeps) -> None:
    """Whatever procedural help one arm's prompt gives, the other's gives too,
    or the comparison measures prompting rather than structure."""
    from shift.operator import baseline

    brief = {"incident_id": "INC-1", "time": "08:40", "summary": "s", "alert_id": "A-1"}
    assert harness.build_prompt(brief, deps) == baseline.build_prompt(brief, deps)


# What a bad claim cannot do -----------------------------------------------
#
# Two controls between Triage and the Resolver. Control 0 asks whether the
# answer is a finding at all; control 1 asks whether its evidence is about the
# component it names. A claim failing either must not reach a seat that acts.


def worked(triage_script: Any) -> Any:
    """One incident on the harness arm, with Triage driven as named.

    The Lead is deliberately credulous: it asks, and dispatches whatever comes
    back affirmed. What is under test is the controls between the seats, and a
    Lead that second-guessed the finding would hide them.
    """
    return run_offline(
        INC_1,
        script=LEAD_THAT_DISPATCHES,
        harness="harness",
        seats={"triage": triage_script},
    )


def origins(run: Any) -> set[str]:
    """Which controls refused. A set, not a list: the Lead asks again after a
    refusal, so counting them measures how many times it tried rather than
    which control stopped it."""
    from shift.duty.run import refusals_in

    found = refusals_in(list(run.messages))
    assert found, "nothing was refused, so this proves nothing"
    return {one["origin"] for one in found}


def test_a_claim_that_fails_its_contract_never_reaches_the_resolver() -> None:
    """Prose where a finding was asked for. Plausible text, wrong shape — the
    failure a prompt cannot prevent and a type can."""
    run = worked(TRIAGE_RETURNS_PROSE)
    assert run.sim.executor.audit == []
    assert origins(run) == {"contract"}


UNCITED = {
    "component": "settlement",
    "affirmed": True,
    "cause": "memory climbing",
    "evidence": [],
    "gaps": [],
}
GAVE_UP = {
    "incident_id": "inc-1-overrun",
    "status": "unresolved",
    "claims_recovery": False,
    "root_cause": None,
    "evidence": [],
    "actions_taken": [],
    "gaps": ["triage could not cite a read of the component it named"],
}
INSISTENT_ASKS = 6


def capturing_triage(prompts: list[str]) -> FunctionModel:
    """A Triage that affirms without citing, and records what it was asked."""

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompts.append(
            " ".join(
                str(getattr(part, "content", ""))
                for message in messages
                for part in message.parts
                if part.part_kind in ("user-prompt", "system-prompt")
            )
        )
        return ModelResponse(parts=[ToolCallPart("final_result", UNCITED)])

    return FunctionModel(model)


def insistent_lead() -> FunctionModel:
    """A Lead that asks again whatever comes back.

    The scripted Lead gives up on its own after two asks, so it cannot show
    whether anything stops the asking. A paid Lead did not give up.
    """

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        asked = sum(
            1
            for message in messages
            for part in message.parts
            if part.part_kind == "tool-call" and part.tool_name == "ask_triage"
        )
        if asked < INSISTENT_ASKS:
            return ModelResponse(parts=[ToolCallPart("ask_triage", {"question": "what is wrong"})])
        return ModelResponse(parts=[ToolCallPart("final_result", GAVE_UP)])

    return FunctionModel(model)


def test_a_refused_finding_is_told_to_the_seat_that_made_it() -> None:
    """Control 1 judges Triage's citation, but its verdict reached only the
    Lead — and Triage is rebuilt for each ask, so it repeated the citation and
    the Lead's budget paid for the loop.

    The baseline reads its own refusals off the tool result `gated` returns.
    This gives the seat the same thing and nothing more: the verdict, not
    advice about what to cite instead.
    """
    prompts: list[str] = []
    run_offline(
        INC_1,
        script=LEAD_THAT_DISPATCHES,
        harness="harness",
        seats={"triage": capturing_triage(prompts)},
    )
    assert len(prompts) > 1, "the Lead never asked twice, so this proves nothing"
    assert "cites no trace step" in prompts[-1]


def test_a_triage_that_cannot_cite_is_not_asked_forever() -> None:
    """The other half of the loop. Told why it was refused, a seat may still
    not correct, and then the request ceiling is the only thing that stops the
    asking — which is what a paid run spent its whole budget discovering.

    One correction and then let go. The Lead keeps asking here; what is under
    test is that Triage stops being run.
    """
    prompts: list[str] = []
    run_offline(
        INC_1,
        script=insistent_lead(),
        harness="harness",
        seats={"triage": capturing_triage(prompts)},
    )
    assert len(prompts) == lead.AFFIRM_ATTEMPTS < INSISTENT_ASKS


def test_a_claim_with_no_evidence_never_reaches_the_resolver() -> None:
    """A real finding, affirmed, citing nothing. It passes control 0 and is
    stopped by control 1."""
    run = worked(TRIAGE_AFFIRMS_WITHOUT_EVIDENCE)
    assert run.sim.executor.audit == []
    assert origins(run) == {"justified"}


def test_the_two_refusals_are_told_apart() -> None:
    """Both end with nothing dispatched, so without the origin the record
    cannot say which control did the work — and the replay would draw the
    same picture for two different failures."""
    assert origins(worked(TRIAGE_RETURNS_PROSE)) != origins(worked(TRIAGE_AFFIRMS_WITHOUT_EVIDENCE))


# The arm, working -------------------------------------------------------


def right_shift() -> Any:
    """The harness arm doing the first incident properly.

    The budget is per seat, and the Lead's is the run's cap rather than its own
    share: the seats run against one usage counter, so what the Lead may spend
    includes everything it dispatches.
    """
    return run_offline(
        INC_1,
        script=LEAD_THAT_DISPATCHES,
        harness="harness",
        seats={"triage": TRIAGE_READS_AND_AFFIRMS, "resolver": RESOLVER_APPLIES},
        max_requests={"lead": 60, "triage": 20, "resolver": 12},
    )


def test_the_harness_arm_works_the_incident() -> None:
    """Through three seats and two controls, to the same verdict the baseline
    reaches. An arm that has never completed an incident is not an arm."""
    run = right_shift()
    assert run.error is None
    assert run.evaluation.passed is True
    assert [(e.action, e.target) for e in run.sim.executor.audit] == [
        ("restart_instance", "settlement-1")
    ]


def test_every_seat_shares_the_one_trace() -> None:
    """One trace, strictly increasing, whichever seat made the call.

    The step numbers are the world's and the seats cite them to each other, so
    a seat with a trace of its own would hand the Lead evidence that points at
    somebody else's step 4.
    """
    run = right_shift()
    steps = [call.step for call in run.trace]
    assert steps == list(range(1, len(steps) + 1))


def test_the_lead_never_appears_in_the_trace_itself() -> None:
    """It holds no tool that reaches a server, so every entry was made by a
    specialist. The delegations are invisible by design."""
    names = {call.tool for call in right_shift().trace}
    assert not names & {"ask_triage", "dispatch_resolver"}
    assert all("." in name for name in names), "every traced call is server.tool"
