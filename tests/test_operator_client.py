"""The operator reaches tools over MCP and mirrors the trace.

The operator holds no simulator. It learns the world's step numbers from the
results it is handed and accumulates a mirror of the trace from them. The
mirror is derived and never authoritative (`plan.md` §7.3) — which is exactly
why it has to be able to say "I was told nothing".

The two end-to-end tests drive a real `Agent`, because `process_tool_call` is
only reached on the path the agent takes; `direct_call_tool` is the function
that callback is handed, so calling it directly tests the mirror not at all.
The model is a `FunctionModel`, so there is no key and no request
(`00-main.md` §6). Scripted models proper arrive at `02-first-line/08`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from shift.operator.client import (
    SEAT_HEADER,
    TraceMirror,
    for_model,
    gated_toolsets,
    toolsets_for,
)
from shift.world.servers import build_http_servers, build_local_servers, mint_tokens
from shift.world.session import open_incident
from tests.conftest import asgi_factory

CASE = Path(__file__).parent / "fixtures" / "cases" / "scored.yaml"
SERVERS = ["tickets", "monitoring", "deployments"]
ENDPOINTS = {name: f"http://world:800{index}/mcp" for index, name in enumerate(SERVERS, start=1)}

READ = "monitoring.get_device_datapoints"
SETTLEMENT = {"device": "settlement"}


def test_the_mirror_records_the_worlds_step_number() -> None:
    mirror = TraceMirror()
    mirror.record(READ, SETTLEMENT, {"step": 7, "tick": 3, "values": []})
    assert mirror.step_for(READ, SETTLEMENT) == 7


def test_a_result_with_no_step_number_is_not_mirrored() -> None:
    """Review Focus 1. A mirror that invents a step number produces a
    `justified` verdict with nothing under it, so the absence is a value."""
    mirror = TraceMirror()
    mirror.record(READ, SETTLEMENT, {"values": []})
    assert mirror.step_for(READ, SETTLEMENT) is None
    assert mirror.steps() == []


def test_a_read_that_failed_is_not_evidence() -> None:
    """`evaluate.py:152-158` counts a read only when `call.error is None`, so a
    mirror offering a failed read as evidence would have the operator cite a
    step its own scorer refuses to count."""
    mirror = TraceMirror()
    mirror.record(READ, SETTLEMENT, {"step": 1, "tick": 2, "error": "timed out"})
    assert mirror.step_for(READ, SETTLEMENT) is None
    assert mirror.steps() == [(1, READ)]


def test_a_retried_read_cites_the_call_that_worked() -> None:
    mirror = TraceMirror()
    mirror.record(READ, SETTLEMENT, {"step": 1, "tick": 2, "error": "timed out"})
    mirror.record(READ, SETTLEMENT, {"step": 2, "tick": 3, "values": []})
    assert mirror.step_for(READ, SETTLEMENT) == 2


def test_the_same_tool_on_a_different_target_is_a_different_step() -> None:
    """Citing *a* read is not citing *the* read (Review Focus 3, commit 6)."""
    mirror = TraceMirror()
    mirror.record(READ, SETTLEMENT, {"step": 1, "tick": 2, "values": []})
    mirror.record(READ, {"device": "market-data"}, {"step": 2, "tick": 3, "values": []})
    assert mirror.step_for(READ, SETTLEMENT) == 1
    assert mirror.step_for(READ, {"device": "market-data"}) == 2


def test_every_server_becomes_its_own_toolset() -> None:
    """Three endpoints, not one. Before the gateway the servers are three
    addresses; afterwards every entry is the gateway and its namespaces route
    (`00-main.md` §4)."""
    toolsets = toolsets_for("baseline", ENDPOINTS, dict.fromkeys(SERVERS, "token"), TraceMirror())
    assert [toolset.id for toolset in toolsets] == SERVERS
    assert [toolset.client.transport.url for toolset in toolsets] == list(ENDPOINTS.values())


@pytest.mark.anyio
async def test_the_mirror_matches_the_authoritative_trace() -> None:
    incident = open_incident(CASE)
    mirror = TraceMirror()
    async with agent_over(incident, "baseline", mirror) as (agent, _):
        await agent.run("look at both components")
    authoritative = [(call.step, call.tool) for call in incident.tools.trace]
    assert len(authoritative) == len(READS)
    assert mirror.steps() == authoritative


@pytest.mark.anyio
async def test_every_call_of_a_turn_that_asked_for_several_carries_its_step() -> None:
    """A real model puts several tool calls in one turn and they run at once.

    The stamp found its own trace entry by comparing the trace's length around
    the call, so in a batch only the one that returned first was numbered and
    the rest of the turn reached the model with no step to cite — reads that
    happened, which `justified` then cannot judge. Over HTTP the transport
    serialises the batch and hides this; the arms go through the in-process
    gateway, where nothing does.
    """
    incident = open_incident(CASE)
    mirror = TraceMirror()
    servers = build_local_servers(incident.tools)
    toolsets = for_model(list(gated_toolsets("triage", servers, mirror)))
    await Agent(FunctionModel(at_once), toolsets=toolsets).run("look at every component")
    authoritative = [(call.step, call.tool) for call in incident.tools.trace]
    assert len(authoritative) == len(AT_ONCE)
    assert mirror.steps() == authoritative


@pytest.mark.anyio
async def test_the_mirror_captures_the_counter_the_run_is_filling() -> None:
    """What the record falls back to when a run raises before producing a
    result. A delegating arm spends most of its requests inside its seats, and
    summing the top-level messages misses every one of them."""
    incident = open_incident(CASE)
    mirror = TraceMirror()
    assert mirror.spent is None, "nothing has run yet"
    async with agent_over(incident, "baseline", mirror) as (agent, _):
        await agent.run("look at both components")
    assert mirror.spent is not None, "no counter was captured"
    assert mirror.spent.requests > 0


@pytest.mark.anyio
async def test_the_seat_and_the_token_are_presented_on_every_request() -> None:
    """The gateway resolves the seat from the presented identity
    (`plan.md` §7.5). Nothing reads the header until `04-24x7/03`, so this is
    the only thing holding it in place until then."""
    incident = open_incident(CASE)
    seen: list[dict[str, str]] = []
    async with agent_over(incident, "triage", TraceMirror(), spy=seen) as (agent, tokens):
        await agent.run("look at both components")
    assert seen, "no request was observed"
    assert {headers.get(SEAT_HEADER) for headers in seen} == {"triage"}
    assert {headers.get("authorization") for headers in seen} == {f"Bearer {tokens['monitoring']}"}


READS = [{"device": "settlement"}, {"device": "market-data"}]


def script(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    """Read each component once, then stop. No key, no request, no model."""
    done = sum(
        1 for message in messages for part in message.parts if part.part_kind == "tool-return"
    )
    if done < len(READS):
        return ModelResponse(parts=[ToolCallPart("get_device_datapoints", READS[done])])
    return ModelResponse(parts=[TextPart("done")])


# One turn's worth of reads, across three servers. Spread on purpose: the
# servers of a world share one trace, so a batch that stays on one of them
# would pass against a stamp held per server and the paid run's batches did not.
AT_ONCE = [
    ("monitoring_get_device_datapoints", {"device": "settlement"}),
    ("monitoring_get_device_datapoints", {"device": "market-data"}),
    ("monitoring_search_logs", {"device": "settlement"}),
    ("deployments_list_deployments", {"service": "settlement"}),
    ("deployments_get_service", {"service": "settlement"}),
    ("tickets_search_issues", {"text": "settlement"}),
]


def at_once(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    """Every read in one turn, the way a model that has made up its mind reads."""
    answered = any(
        part.part_kind == "tool-return" for message in messages for part in message.parts
    )
    if answered:
        return ModelResponse(parts=[TextPart("done")])
    return ModelResponse(parts=[ToolCallPart(tool, args) for tool, args in AT_ONCE])


@asynccontextmanager
async def agent_over(
    incident: Any, seat: str, mirror: TraceMirror, spy: list[dict[str, str]] | None = None
) -> AsyncIterator[tuple[Agent[None, str], dict[str, str]]]:
    """An agent on production's own toolsets, with only the socket replaced.

    The endpoint, the bearer token and the seat header are the ones
    `toolsets_for` set, so what reaches the server is what the containers would
    send — see `tests/conftest.py` for why no port opens, and for what this
    cannot catch.
    """
    tokens = mint_tokens(incident)
    servers = build_http_servers(incident, tokens)
    toolsets = toolsets_for(seat, {"monitoring": ENDPOINTS["monitoring"]}, tokens, mirror)
    async with AsyncExitStack() as stack:
        for toolset in toolsets:
            # `MCPToolset.id` is optional in general; `toolsets_for` always
            # sets it to the server name, and that pairing is the point.
            assert toolset.id in servers, toolset.id
            app = servers[toolset.id].http_app()
            await stack.enter_async_context(app.router.lifespan_context(app))
            toolset.client.transport.httpx_client_factory = asgi_factory(app, spy)
        yield Agent(FunctionModel(script), toolsets=toolsets), tokens


def test_the_runs_mirror_does_not_outlive_the_run() -> None:
    """A shift works several incidents in one process. A mirror left set by
    the first would have the second's calls attributed to the seats that made
    the first one's, and both records would be wrong while looking full."""
    from shift.operator.client import current_mirror, filling

    with filling() as mine:
        assert current_mirror() is mine
    assert current_mirror() is not mine


def test_an_arm_built_outside_a_run_still_gets_a_mirror() -> None:
    """Fresh rather than refused. A test asking what a seat is offered has no
    runner to report to and should not need one."""
    from shift.operator.client import current_mirror

    assert current_mirror().calls == []
