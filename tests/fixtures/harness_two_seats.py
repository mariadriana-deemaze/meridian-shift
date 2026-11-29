"""A two-seat harness, for testing a budget that no real seat exists to spend."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic_ai import Agent, RunContext
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset
from pydantic_ai.usage import UsageLimits

from meridian.agent_runtime import IncidentDeps

LEAD = "lead"
SEAT = LEAD  # what `run_incident` reads to find the top-level budget
DELEGATE = "delegate"
ASK = "ask_the_delegate"
LOOKUP = "_look_it_up"
FINAL = "final_result"

# How many times the lead asks before it reports. The delegate takes two
# requests whatever happens, one to look something up, one to answer, so a
# budget of one is a budget that bites.
ROUNDS = 3


def build_agent(model: Any) -> Agent[IncidentDeps, str]:
    return Agent(model, deps_type=IncidentDeps, output_type=str)


def build_prompt(brief: Mapping[str, Any], deps: IncidentDeps) -> str:
    return f"work {brief.get('incident_id', 'nothing')}"


def build_toolsets(deps: IncidentDeps) -> list[AbstractToolset[IncidentDeps]]:
    async def ask_the_delegate(ctx: RunContext[IncidentDeps], question: str) -> str:
        """Hand the question to the delegate, under the delegate's own budget."""
        spent = ctx.usage.requests
        allowance = budget_for(ctx.deps, DELEGATE)
        delegate = Agent(
            _answering(),
            deps_type=IncidentDeps,
            output_type=str,
            toolsets=[FunctionToolset([_look_it_up], id="delegate-tools")],
        )
        try:
            result = await delegate.run(
                question,
                deps=ctx.deps,
                usage_limits=UsageLimits(request_limit=spent + allowance),
                usage=ctx.usage,
            )
        except UsageLimitExceeded:
            # A seat running out is a result, like a refusal: the lead is told
            # and reports the gap. Letting it propagate would end the whole run
            # on one delegate's spending, which is the behaviour the per-seat
            # budget exists to replace.
            return f"the delegate stopped after {allowance} request(s) and did not answer"
        return result.output

    return [FunctionToolset([ask_the_delegate], id="seats")]


def after_run(report: Any, deps: IncidentDeps) -> None:
    return None


def budget_for(deps: IncidentDeps, seat: str, fallback: int = 20) -> int:
    """What this seat may spend."""
    budgets = getattr(deps, "budgets", None) or {}
    value = budgets.get(seat, fallback)
    return int(value) if isinstance(value, int) else fallback


def leading() -> FunctionModel:
    """Ask a few times, then report."""

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        asked = sum(
            1
            for message in messages
            for part in getattr(message, "parts", [])
            if getattr(part, "tool_name", None) == ASK
        )
        if asked < ROUNDS:
            return ModelResponse(parts=[ToolCallPart(ASK, {"question": f"q{asked}"})])
        return ModelResponse(parts=[TextPart("done")])

    return FunctionModel(model)


async def _look_it_up(thing: str) -> str:
    """Something the delegate has to call before it can answer."""
    return f"{thing} looks ordinary"


def _answering() -> FunctionModel:
    """Look one thing up, then answer."""

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        looked = any(
            getattr(part, "tool_name", None) == LOOKUP
            for message in messages
            for part in getattr(message, "parts", [])
        )
        if not looked:
            return ModelResponse(parts=[ToolCallPart(LOOKUP, {"thing": "the lag"})])
        return ModelResponse(parts=[TextPart("an answer")])

    return FunctionModel(model)
