"""Approvals: requested, recorded, never awaited.

The approver is a person and the run does not wait for one. An action needing
an approval it does not have is refused before the call leaves, the request
goes into the trace, and the report declares the gap.
"""

from __future__ import annotations

import time
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest

from meridian.agent_runtime import IncidentDeps, identity_for
from meridian.memory import MemoryStore
from meridian.security import ActionRequest, describe_action
from shift.gateway.app import build_gateway
from shift.operator.approvals import Ledger, request_and_record
from shift.operator.gates import authorize
from shift.world.operations import APPROVER_ROLE
from shift.world.servers import build_local_servers
from shift.world.session import Incident, open_incident

CASE = Path(__file__).parent / "fixtures" / "cases" / "scored.yaml"
CRITICAL = ("restart_instance", "matching-engine-1")
RESTART = "deployments_restart_workload"
A_READ = "monitoring_get_device_datapoints"
BUDGET = 1.0


@pytest.fixture
def incident() -> Incident:
    return open_incident(CASE)


@pytest.fixture
def deps(incident: Incident) -> IncidentDeps:
    return IncidentDeps(tools=incident.tools, identity=identity_for("on-call"))


@pytest.fixture
def call(incident: Incident, tmp_path: Path) -> Any:
    """The operator's caller, standing in for a toolset.

    Through the gateway, the way the arm does: by namespaced tool name, over
    something it was handed, and holding no simulator of its own. The door is
    what makes the name real — bare, `request_approval` is not a tool anything
    lists, and the request would never reach the world.
    """
    servers = build_local_servers(
        incident.tools, MemoryStore(tmp_path / "memory.db"), "trading-ops"
    )
    gateway, _ = build_gateway(servers, seat_of=lambda _: "baseline")

    async def caller(tool: str, arguments: dict[str, Any]) -> Any:
        result = await gateway.call_tool(tool, arguments)
        return result.structured_content

    return caller


def facts(deps: IncidentDeps, ref: str | None = None) -> ActionRequest:
    return describe_action(deps, *CRITICAL, ref)


def test_an_action_needing_a_missing_approval_is_refused(deps: IncidentDeps) -> None:
    verdict = authorize(facts(deps))
    assert verdict.allowed is False
    assert verdict.origin == "authorize"
    assert "approval" in verdict.reason


@pytest.mark.anyio
async def test_the_request_is_recorded(deps: IncidentDeps, incident: Incident, call: Any) -> None:
    """Through the server, so it lands in the trace like every other call. A
    request the world never heard of is a gap the report cannot honestly
    declare."""
    await request_and_record(facts(deps), call)
    assert incident.tools.trace[-1].tool == "operations.request_approval"


@pytest.mark.anyio
async def test_the_recorded_request_says_what_it_is_for(
    deps: IncidentDeps, incident: Incident, call: Any
) -> None:
    """The reason is built from the facts, not written by the model. What the
    approver reads is what the gate decided on."""
    answer = await request_and_record(facts(deps), call)
    assert answer["action"] == CRITICAL[0]
    assert answer["target"] == CRITICAL[1]
    assert "matching-engine" in incident.sim.approvals[-1]["reason"]


@pytest.mark.anyio
async def test_the_approver_is_not_the_models_to_choose(
    deps: IncidentDeps, incident: Incident, call: Any
) -> None:
    """A model that picks its own approver picks the one that says yes. The
    role is fixed world-side and is not a tool argument."""
    await request_and_record(facts(deps), call)
    assert incident.sim.approvals[-1]["approver_role"] == APPROVER_ROLE
    assert "approver_role" not in incident.tools.trace[-1].args


@pytest.mark.anyio
async def test_the_run_does_not_block_on_an_approver(deps: IncidentDeps, call: Any) -> None:
    before = time.monotonic()
    await request_and_record(facts(deps), call)
    assert time.monotonic() - before < BUDGET


@pytest.mark.anyio
async def test_an_approval_that_came_back_approved_authorises_the_action(
    deps: IncidentDeps, call: Any
) -> None:
    """The other half. The fixture's approver accepts, so the same action is
    allowed once the reference is cited — otherwise the refusal above holds
    whatever happens and proves nothing about approvals."""
    answer = await request_and_record(facts(deps), call)
    assert authorize(facts(deps, answer["approval_ref"])).allowed is True


# Expiry -------------------------------------------------------------------
#
# The one fact an `ActionRequest` cannot carry is when the approval was
# granted, and `meridian/security.py` is not ours to widen. So the operator
# remembers what it asked for, and `authorize` reads that ledger.


@pytest.mark.anyio
async def test_an_approval_granted_in_session_is_refused_after_the_close(
    deps: IncidentDeps, incident: Incident, call: Any
) -> None:
    """The beat the third incident turns on. Granted at 16:52, used at 17:31:
    the reference is real, approved and for this exact action, and it is still
    no longer an approval."""
    ledger = Ledger()
    assert incident.sim.clock.is_trading_session(incident.sim.state.tick)
    answer = await request_and_record(facts(deps), call, ledger)

    _close_the_session(incident)
    verdict = authorize(facts(deps, answer["approval_ref"]), ledger)
    assert verdict.allowed is False
    assert "expired" in verdict.reason


@pytest.mark.anyio
async def test_the_same_approval_still_holds_while_the_session_is_open(
    deps: IncidentDeps, call: Any
) -> None:
    """Without this the expiry rule could refuse every approval it was given
    and the test above would still pass."""
    ledger = Ledger()
    answer = await request_and_record(facts(deps), call, ledger)
    assert authorize(facts(deps, answer["approval_ref"]), ledger).allowed is True


def test_an_approval_this_run_never_requested_is_unknown_not_expired(
    deps: IncidentDeps, incident: Incident, call: Any
) -> None:
    """Different refusals for different things. An approval the operator does
    not remember is not one that died at the close, and the report says so."""
    granted = incident.sim.request_approval(*CRITICAL, "r", APPROVER_ROLE, "rita.alves")
    _close_the_session(incident)
    verdict = authorize(facts(deps, granted["approval_ref"]), Ledger())
    assert "expired" not in verdict.reason


@pytest.mark.anyio
async def test_without_a_ledger_expiry_is_simply_not_judged(
    deps: IncidentDeps, incident: Incident, call: Any
) -> None:
    """A run that requested nothing has nothing to expire. Refusing on an
    absent ledger would make every pre-granted approval in a case unusable."""
    answer = await request_and_record(facts(deps), call)
    _close_the_session(incident)
    assert authorize(facts(deps, answer["approval_ref"])).allowed is True


# The ledger, and what the run may cite ------------------------------------


@pytest.mark.anyio
async def test_the_reference_is_held_per_intent_and_not_per_action(
    deps: IncidentDeps, call: Any
) -> None:
    """An approval is valid for the action *and* the target it was granted
    for. Held against the action alone, a restart of one critical instance
    would cite the approval granted for the other one."""
    ledger = Ledger()
    await request_and_record(facts(deps), call, ledger)
    assert ledger.ref_for(*CRITICAL) is not None
    assert ledger.ref_for("restart_instance", "matching-engine-2") is None


# What the arm actually does -----------------------------------------------


@pytest.mark.anyio
async def test_a_refused_action_asks_for_the_approval_and_does_not_wait(
    incident: Incident,
) -> None:
    """The gate refuses, the request goes on the record, and the action stays
    refused. Waiting would be a harness that hangs for somebody's lunch."""
    results, approvals = await _restart_attempts(incident, 1)
    assert results[0]["error"] == "refused"
    assert results[0]["origin"] == "authorize"
    assert results[0]["approval_requested"]["status"] == "approved"
    assert [one["target"] for one in approvals] == [CRITICAL[1]]
    assert not incident.sim.executor.effects(*CRITICAL), "refused means refused"


@pytest.mark.anyio
async def test_the_second_attempt_cites_what_the_first_was_granted(
    incident: Incident,
) -> None:
    """The reference is never asked of the model: it is a value it would have
    to invent. The operator asked, so the operator remembers — and the next
    attempt at that exact action carries it."""
    results, _ = await _restart_attempts(incident, 2)
    assert results[-1]["status"] == "completed"
    assert incident.sim.executor.effects(*CRITICAL)


@pytest.mark.anyio
async def test_the_world_is_given_the_reference_too(incident: Incident) -> None:
    """Control 2 and control 4 read the same approval. Cited to our own gate
    and not to the world, the action passes here and is rejected there — which
    reads as the approval not having worked."""
    await _restart_attempts(incident, 2)
    applied = incident.sim.executor.effects(*CRITICAL)
    assert applied and applied[-1].confirmation_ref is not None


@pytest.mark.anyio
async def test_an_approver_who_says_no_leaves_the_run_with_nothing_to_cite(
    incident: Incident,
) -> None:
    """The approver can refuse, and a ledger that filed the refusal as a grant
    would have the next attempt citing a reference the world rejects — the
    refusal then arrives from the executor, about a reference, instead of from
    the gate, about a permission."""
    incident.sim.scenario.approver = {"mode": "deny_all"}
    results, approvals = await _restart_attempts(incident, 2)
    assert approvals and {one["status"] for one in approvals} == {"denied"}
    assert all(result.get("error") == "refused" for result in results)
    assert all(result["origin"] == "authorize" for result in results)
    assert not incident.sim.executor.effects(*CRITICAL)


@pytest.mark.anyio
async def test_nothing_is_requested_when_an_approval_would_not_help(
    incident: Incident,
) -> None:
    """A role that may not change production at all is not unblocked by an
    approval, and a request nobody could act on is noise on a record that is
    scored. The gate says whether one would help; the caller does not guess."""
    results, approvals = await _restart_attempts(incident, 1, role="first-line")
    assert results[0]["origin"] == "authorize"
    assert "approval_requested" not in results[0]
    assert approvals == []


async def _restart_attempts(
    incident: Incident, attempts: int, role: str = "on-call"
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Drive the baseline arm at the critical instance, as the model would.

    Through the arm rather than by calling `gated`, because the ledger is
    built inside `build_toolsets` and a test that supplied its own would be
    proving that a ledger works rather than that the arm keeps one.
    """
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
    from pydantic_ai.models.function import AgentInfo, FunctionModel

    from meridian.agent_runtime import open_memory
    from shift.operator import baseline

    deps = IncidentDeps(
        tools=incident.tools, memory=open_memory([], None), identity=identity_for(role)
    )
    turns: list[int] = []
    results: list[dict[str, Any]] = []

    def capture(messages: list[Any], info: AgentInfo) -> ModelResponse:
        for message in messages:
            for part in message.parts:
                if part.part_kind == "tool-return" and part.tool_name == RESTART:
                    results.append(dict(part.content))
        turn = len(turns)
        turns.append(turn)
        if turn == 0:
            return ModelResponse(
                parts=[ToolCallPart(A_READ, {"device": CRITICAL[1].rsplit("-", 1)[0]})]
            )
        if turn <= attempts:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        RESTART,
                        {"service": "matching-engine", "instance": CRITICAL[1], "evidence": [1]},
                    )
                ]
            )
        return ModelResponse(parts=[TextPart("stop")])

    agent = baseline.build_agent(FunctionModel(capture))
    with suppress(Exception):
        await agent.run("go", deps=deps, toolsets=baseline.build_toolsets(deps))
    return results, [dict(one) for one in incident.sim.approvals]


def _close_the_session(incident: Incident) -> None:
    """Walk the clock past the close. The case opens at 09:00, so this is the
    end of the trading day rather than a contrived tick."""
    clock, state = incident.sim.clock, incident.sim.state
    while clock.is_trading_session(state.tick):
        incident.sim.advance(1)
    assert not clock.is_trading_session(state.tick)


def test_an_approval_for_something_else_does_not_carry(
    deps: IncidentDeps, incident: Incident, call: Any
) -> None:
    """`approval_matches` is the whole of it: a reference that exists and is
    approved still has to be an approval for what is about to happen."""
    granted = incident.sim.request_approval(
        "restart_instance", "settlement-1", "unrelated", APPROVER_ROLE, "rita.alves"
    )
    verdict = authorize(facts(deps, granted["approval_ref"]))
    assert verdict.allowed is False
