"""A two-seat harness, for testing a budget that no real seat exists to spend.

One delegating agent and one delegate, both scripted. The per-seat budget lands
before `shift/operator/seats/` does, and a budget cannot be tested without a
fan-out — so this is the smallest fan-out that is one: a lead that calls a
delegate as a tool, and a delegate that answers.

It is a fixture and not a seat. What it proves is that the limit is applied per
agent and the usage summed afterwards, which is a property of `run_incident`
rather than of any particular arrangement of seats.
"""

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
# requests whatever happens — one to look something up, one to answer — so a
# budget of one is a budget that bites.
ROUNDS = 3


def build_agent(model: Any) -> Agent[IncidentDeps, str]:
    return Agent(model, deps_type=IncidentDeps, output_type=str)


def build_prompt(brief: Mapping[str, Any], deps: IncidentDeps) -> str:
    return f"work {brief.get('incident_id', 'nothing')}"


def build_toolsets(deps: IncidentDeps) -> list[AbstractToolset[IncidentDeps]]:
    async def ask_the_delegate(ctx: RunContext[IncidentDeps], question: str) -> str:
        """Hand the question to the delegate, under the delegate's own budget.

        Two things have to be true at once, and they pull against each other.

        `usage=ctx.usage` is what makes the delegate's tokens reach the
        parent's total. Without it the fan-out is invisible to `result.usage`
        and the undercount the edit exists to fix moves one layer out.

        But a shared counter already holds what the lead spent, so a bare
        `request_limit=12` is a cap on the whole run rather than an allowance
        for this seat. Adding the allowance to what is already spent is what
        makes it per-seat again.
        """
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
    """What this seat may spend. Absent from the dict means the default."""
    budgets = getattr(deps, "budgets", None) or {}
    value = budgets.get(seat, fallback)
    return int(value) if isinstance(value, int) else fallback


def leading() -> FunctionModel:
    """Ask a few times, then report. Each ask is one model request."""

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
    """Something the delegate has to call before it can answer.

    A text part is already a final output for `output_type=str`, so a delegate
    that only ever returns text finishes in one request and no budget of one
    can bite it. A tool call forces a second turn, which is what makes the
    exhaustion test exercise exhaustion.
    """
    return f"{thing} looks ordinary"


def _answering() -> FunctionModel:
    """Look one thing up, then answer. Two requests, so a budget of one is
    exceeded rather than merely tight."""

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
