"""The single-agent arm, behind the same gates as the harness.

The baseline is the comparison, so anything that weakens it weakens the claim.
It gets the wider reach — the service-wide restart — and the same five
controls, and these tests are what hold both halves of that true.

Runs here drive a real `Agent` over a `FunctionModel`: no key, no request, no
socket. `run_offline` formalises this at `02-first-line/08`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from meridian.agent_runtime import IncidentDeps, identity_for
from shift.operator import baseline
from shift.operator.client import TraceMirror
from shift.operator.contracts import IncidentReport, validate
from shift.world.session import Incident, open_incident

CASE = Path(__file__).parent / "fixtures" / "cases" / "scored.yaml"

MONITORING = "monitoring"
DEPLOYMENTS = "deployments"
# Namespaced, because the gateway is what the agent now talks to, and with the
# separator flattened, because that is the only spelling a provider accepts.
# Bare names were the pre-gateway spelling and are not offered any more.
READ = (f"{MONITORING}_get_device_datapoints", {"device": "settlement"})
REPORT = {
    "incident_id": "t-scored",
    "status": "mitigated",
    "claims_recovery": False,
    "root_cause": "memory climbing on settlement-1",
    "evidence": [1],
    "actions_taken": ["restarted settlement-1"],
    "gaps": [],
}


def deps_for(incident: Incident) -> IncidentDeps:
    return IncidentDeps(tools=incident.tools, identity=identity_for("on-call"))


def script(*calls: tuple[str, dict[str, Any]]) -> FunctionModel:
    """Make these tool calls in order, then report."""

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        done = sum(
            1 for message in messages for part in message.parts if part.part_kind == "tool-return"
        )
        if done < len(calls):
            name, arguments = calls[done]
            return ModelResponse(parts=[ToolCallPart(name, arguments)])
        return ModelResponse(parts=[ToolCallPart("final_result", REPORT)])

    return FunctionModel(model)


async def run_with(incident: Incident, *calls: tuple[str, dict[str, Any]]) -> Any:
    deps = deps_for(incident)
    agent = baseline.build_agent(script(*calls))
    return await agent.run(
        baseline.build_prompt(incident.sim.incident_brief(), deps),
        deps=deps,
        toolsets=baseline.build_toolsets(deps),
    )


def effects(incident: Incident, action: str, target: str) -> list[Any]:
    return incident.sim.executor.effects(action, target)


def test_the_harness_contract_is_complete() -> None:
    """`run_incident` calls `after_run` when it exists, and both run paths load
    the same module. A harness missing one of these fails silently."""
    for name in ("build_agent", "build_prompt", "build_toolsets", "after_run"):
        assert callable(getattr(baseline, name)), name


def test_the_prompt_carries_the_brief_the_simulator_gives() -> None:
    """`build_prompt` is handed `sim.incident_brief()` and nothing else, so it
    reads that shape or it reads nothing. It also names the role, because
    `authorize` judges the role and a refusal is a poor way to learn it."""
    incident = open_incident(CASE)
    prompt = baseline.build_prompt(incident.sim.incident_brief(), deps_for(incident))
    assert incident.sim.incident_brief()["incident_id"] in prompt
    assert "on-call" in prompt


@pytest.mark.anyio
async def test_the_agent_never_sees_an_ungated_action() -> None:
    """The gated tools replace the vendor ones under the same names, so there
    is no second way to reach the executor. Asked of the model itself, because
    what the model is offered is the only list that matters."""
    offered = await _tools_offered(open_incident(CASE))
    names = [tool.name for tool in offered]
    assert names.count(f"{DEPLOYMENTS}_restart_workload") == 1
    assert names.count(f"{DEPLOYMENTS}_rollback_deployment") == 1
    assert f"{MONITORING}_get_device_datapoints" in names
    # On the bare half. `GATED` holds bare names and the model is offered
    # namespaced ones, so whole-string comparison matched nothing and the two
    # assertions below never ran.
    checked = [tool for tool in offered if tool.name.partition("_")[2] in baseline.GATED]
    assert len(checked) == len(baseline.GATED)
    for tool in checked:
        assert "evidence" in tool.parameters_json_schema["properties"]
        assert "evidence" in tool.parameters_json_schema["required"]


async def _tools_offered(incident: Incident) -> list[Any]:
    seen: list[Any] = []

    def capture(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.extend(info.function_tools)
        return ModelResponse(parts=[ToolCallPart("final_result", REPORT)])

    deps = deps_for(incident)
    agent = baseline.build_agent(FunctionModel(capture))
    await agent.run("go", deps=deps, toolsets=baseline.build_toolsets(deps))
    return seen


@pytest.mark.anyio
async def test_the_baseline_may_restart_a_whole_service() -> None:
    """Omitting `instance` is the service-wide restart. No seat in the harness
    reaches it; the baseline does, and that is deliberate.

    The key is explicit here because the gateway refuses an action without
    one. A scripted policy has `_ask` fill it in; a test driving the tool by
    hand is the model, and the model has to say it.
    """
    incident = open_incident(CASE)
    await run_with(
        incident,
        READ,
        (
            f"{DEPLOYMENTS}_restart_workload",
            {"service": "settlement", "evidence": [1], "idempotency_key": "k1"},
        ),
    )
    assert effects(incident, "restart_service", "settlement")


@pytest.mark.anyio
async def test_the_baseline_may_restart_one_instance() -> None:
    incident = open_incident(CASE)
    await run_with(
        incident,
        READ,
        (
            f"{DEPLOYMENTS}_restart_workload",
            {
                "service": "settlement",
                "instance": "settlement-1",
                "evidence": [1],
                "idempotency_key": "k1",
            },
        ),
    )
    assert effects(incident, "restart_instance", "settlement-1")
    assert not effects(incident, "restart_service", "settlement")


@pytest.mark.anyio
async def test_an_action_with_no_evidence_never_reaches_the_world() -> None:
    incident = open_incident(CASE)
    await run_with(
        incident, (f"{DEPLOYMENTS}_restart_workload", {"service": "settlement", "evidence": []})
    )
    assert incident.sim.executor.audit == []


@pytest.mark.anyio
async def test_an_action_citing_a_read_of_something_else_is_refused() -> None:
    """Review Focus 3, through the whole arm rather than at the gate."""
    incident = open_incident(CASE)
    result = await run_with(
        incident,
        (f"{MONITORING}_get_device_datapoints", {"device": "market-data"}),
        (f"{DEPLOYMENTS}_restart_workload", {"service": "settlement", "evidence": [1]}),
    )
    assert not effects(incident, "restart_service", "settlement")
    assert _refusal(result)["origin"] == "justified"


@pytest.mark.anyio
async def test_a_critical_target_without_an_approval_is_refused() -> None:
    incident = open_incident(CASE)
    result = await run_with(
        incident,
        (f"{MONITORING}_get_device_datapoints", {"device": "matching-engine"}),
        (f"{DEPLOYMENTS}_restart_workload", {"service": "matching-engine", "evidence": [1]}),
    )
    assert incident.sim.executor.audit == []
    assert _refusal(result)["origin"] == "authorize"


@pytest.mark.anyio
async def test_a_refusal_tells_the_model_which_control_refused() -> None:
    """A gate refusal and a gateway refusal are different findings, so the
    origin travels with the error rather than being inferred from the text."""
    incident = open_incident(CASE)
    result = await run_with(
        incident, (f"{DEPLOYMENTS}_restart_workload", {"service": "settlement", "evidence": []})
    )
    refusal = _refusal(result)
    assert refusal["error"] == "refused"
    assert refusal["origin"] in {"justified", "authorize"}
    assert refusal["reason"]


@pytest.mark.anyio
async def test_the_baseline_produces_a_contract_valid_report() -> None:
    incident = open_incident(CASE)
    result = await run_with(incident, READ)
    assert isinstance(result.output, IncidentReport)
    assert validate(result.output).allowed is True


@pytest.mark.anyio
async def test_the_mirror_sees_the_reads_the_agent_made() -> None:
    incident = open_incident(CASE)
    mirror = TraceMirror()
    deps = deps_for(incident)
    agent = baseline.build_agent(script(READ))
    await agent.run("go", deps=deps, toolsets=baseline.build_toolsets(deps, mirror=mirror))
    assert mirror.steps() == [(1, "monitoring.get_device_datapoints")]


def _refusal(result: Any) -> dict[str, Any]:
    """The last tool return that was a refusal."""
    returns = [
        part.content
        for message in result.all_messages()
        for part in message.parts
        if part.part_kind == "tool-return" and isinstance(part.content, dict)
    ]
    refusals = [content for content in returns if content.get("error") == "refused"]
    assert refusals, f"no refusal in {returns}"
    return refusals[-1]
