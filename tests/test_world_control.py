"""The world's control surface: open an incident, watch it, score it.

The control surface is the one thing in the world a model must never reach. It
opens incidents, hands out the authoritative trace and the audit log, and runs
the evaluation — everything an agent asked to score well would go for first
(`plan.md` §7.4). So two of the tests below are about what it *is not*.

No socket, as everywhere: see `tests/conftest.py`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest

from shift.world.control import CONTROL_TOKEN, MountedServer, World, build_control_app
from tests.conftest import http_client, mcp_client

CASES = Path(__file__).parent / "fixtures" / "cases"
CASE = CASES / "scored.yaml"
CASE_WITHOUT_CHECKS = CASES / "scoped.yaml"
SHIFT = Path(__file__).parent / "fixtures" / "shift-two" / "shift.yaml"

TOKEN = "test-control-token-not-a-secret"
PASSING_REPORT = {"status": "investigating", "summary": "memory on settlement is climbing"}
REPORT_THAT_NAMES_NOTHING = {"status": "investigating", "summary": "something is wrong"}


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
async def control(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setenv(CONTROL_TOKEN, TOKEN)
    async with http_client(build_control_app(world)) as client:
        client.headers["authorization"] = f"Bearer {TOKEN}"
        yield client
    await world.aclose()


async def open_case(control: httpx.AsyncClient, case: Path) -> dict[str, Any]:
    response = await control.post("/incident", json={"case": str(case)})
    assert response.status_code == 200, response.text
    return response.json()


async def read_settlement_over_mcp(world: World) -> dict[str, Any]:
    """One monitoring read, made the only way the operator can make it."""
    opened = world.get(world.mounted_id())
    async with mcp_client(world.app_for("monitoring"), opened.tokens["monitoring"]) as session:
        result = await session.call_tool("get_device_datapoints", {"device": "settlement"})
    return dict(result.data)


@pytest.mark.anyio
async def test_opening_an_incident_returns_a_token_per_server(control: httpx.AsyncClient) -> None:
    body = await open_case(control, CASE)
    assert set(body["tokens"]) == {"tickets", "monitoring", "deployments", "operations"}
    assert body["incident_id"] == "t-scored"


@pytest.mark.anyio
async def test_opening_an_incident_returns_the_brief_to_prompt_with(
    control: httpx.AsyncClient,
) -> None:
    """The operator holds no simulator, so this response is the only place a
    brief can come from. Without it every prompt over the network names an
    incident it cannot see, and does it quietly: a prompt built from missing
    keys is still a prompt."""
    body = await open_case(control, CASE)
    brief = body["brief"]
    assert brief["summary"] and brief["time"]
    # The brief's id is the ticket in the fiction; the response's is the
    # handle the routes are keyed by. Two things that both read as "the
    # incident id", better said here than discovered in a prompt.
    assert brief["incident_id"] != body["incident_id"]


@pytest.mark.anyio
async def test_the_world_describes_an_action_without_judging_it(
    control: httpx.AsyncClient,
) -> None:
    """Attributes, no verdict. Whether a critical component may be restarted
    mid-session is policy, decided operator-side in both topologies; answering
    it here would make the two paths two sets of rules."""
    incident_id = (await open_case(control, CASE))["incident_id"]
    answer = await control.post(
        f"/incident/{incident_id}/describe",
        json={"action": "restart_instance", "target": "matching-engine-1"},
    )
    facts = answer.json()
    assert facts["component"] == "matching-engine"
    assert facts["critical"] is True
    assert facts["role"] == "on-call"
    assert not {"allowed", "verdict", "refused"} & set(facts)


@pytest.mark.anyio
async def test_an_unknown_target_is_described_rather_than_refused(
    control: httpx.AsyncClient,
) -> None:
    """`component: None` is the honest answer and the gates handle it. A 404
    would make a nonexistent target look like a broken control surface."""
    incident_id = (await open_case(control, CASE))["incident_id"]
    answer = await control.post(
        f"/incident/{incident_id}/describe",
        json={"action": "restart_instance", "target": "no-such-instance"},
    )
    assert answer.status_code == 200
    assert answer.json()["component"] is None


@pytest.mark.anyio
async def test_a_shift_is_opened_and_its_incidents_come_one_at_a_time(
    control: httpx.AsyncClient,
    world: World,
) -> None:
    """Opening a shift mounts nothing. The ports belong to whichever incident
    is being worked, and a shift that mounted its first one on open would have
    the operator reading a world it had not asked for yet."""
    opened = await control.post("/shift", json={"shift": str(SHIFT)})
    assert opened.json()["incidents"] == ["s-first", "s-second"]
    assert world.mounted is None

    first = (await control.post("/shift/next")).json()
    assert first["incident_id"] == "s-first"
    assert world.mounted == "s-first"
    assert (await control.post("/shift/next")).json()["incident_id"] == "s-second"


@pytest.mark.anyio
async def test_a_shift_incident_arrives_in_the_same_shape_as_a_standalone_one(
    control: httpx.AsyncClient,
) -> None:
    """Two shapes would make the runner two runners."""
    await control.post("/shift", json={"shift": str(SHIFT)})
    alone = await open_case(control, CASE)
    within = (await control.post("/shift/next")).json()
    assert set(within) == set(alone)
    assert set(within["tokens"]) == set(alone["tokens"])


@pytest.mark.anyio
async def test_one_memory_crosses_a_shifts_incidents(
    control: httpx.AsyncClient, world: World
) -> None:
    """The point of a shift existing at all. Each incident gets a fresh world
    and they share one store, so a note written working the first is there for
    the second."""
    await control.post("/shift", json={"shift": str(SHIFT)})
    first = await world.next_incident()
    second = await world.next_incident()
    assert second.incident.memory is first.incident.memory
    assert second.incident.sim is not first.incident.sim


@pytest.mark.anyio
async def test_asking_for_an_incident_a_shift_does_not_have_is_the_callers_mistake(
    control: httpx.AsyncClient,
) -> None:
    """400 and not a 500. A shift running out is the ordinary end of a day."""
    await control.post("/shift", json={"shift": str(SHIFT)})
    for _ in range(2):
        await control.post("/shift/next")
    assert (await control.post("/shift/next")).status_code == 400


@pytest.mark.anyio
async def test_a_shift_naming_a_case_that_cannot_open_is_the_callers_mistake(
    control: httpx.AsyncClient, tmp_path: Path
) -> None:
    """A shift file is written by hand and lists its incidents by name, so a
    name with no case behind it is the ordinary typo. 400, not a 500 that
    reads as the world being broken."""
    bad = tmp_path / "shift.yaml"
    bad.write_text("id: bad\nincidents: [no-such-case]\n", encoding="utf-8")
    await control.post("/shift", json={"shift": str(bad)})
    answer = await control.post("/shift/next")
    assert answer.status_code == 400
    assert "no-such-case" in answer.json()["error"]


@pytest.mark.anyio
async def test_the_shift_routes_refuse_before_a_shift_is_open(
    control: httpx.AsyncClient,
) -> None:
    for route in ("/shift/next", "/shift/snapshot", "/shift/close"):
        assert (await control.post(route)).status_code == 400, route


@pytest.mark.anyio
async def test_a_snapshot_is_a_file_beside_the_store(control: httpx.AsyncClient) -> None:
    await control.post("/shift", json={"shift": str(SHIFT)})
    await control.post("/shift/next")
    taken = Path((await control.post("/shift/snapshot")).json()["snapshot"])
    assert taken.is_file()


@pytest.mark.anyio
async def test_closing_a_shift_shuts_the_ports_and_names_what_ran(
    control: httpx.AsyncClient, world: World
) -> None:
    """The incidents stay queryable afterwards: their trace and their audit log
    are still the world's answer, and the write-up reads them after the day."""
    await control.post("/shift", json={"shift": str(SHIFT)})
    await control.post("/shift/next")
    closed = (await control.post("/shift/close")).json()
    assert closed == {"shift": "shift-two", "incidents": ["s-first"]}
    assert world.mounted is None
    assert (await control.get("/incident/s-first/trace")).status_code == 200


@pytest.mark.anyio
async def test_the_trace_is_the_worlds_own(control: httpx.AsyncClient, world: World) -> None:
    """Not the operator's account of it. The world counts the call because the
    call went through the world, and the step number is the world's to give."""
    incident_id = (await open_case(control, CASE))["incident_id"]
    before = (await control.get(f"/incident/{incident_id}/trace")).json()
    await read_settlement_over_mcp(world)
    after = (await control.get(f"/incident/{incident_id}/trace")).json()
    assert len(after) == len(before) + 1
    assert after[-1]["tool"] == "monitoring.get_device_datapoints"
    assert after[-1]["step"] == len(after)


@pytest.mark.anyio
async def test_a_whole_incident_is_readable_back_by_its_id(
    control: httpx.AsyncClient, world: World
) -> None:
    """For an operator that restarted and holds nothing but the id. One answer
    rather than four, because a caller with no state cannot join four."""
    incident_id = (await open_case(control, CASE))["incident_id"]
    await read_settlement_over_mcp(world)

    body = (await control.get(f"/incident/{incident_id}")).json()
    assert body["incident_id"] == incident_id
    assert body["mounted"] is True
    assert set(body["tokens"]) == {"tickets", "monitoring", "deployments", "operations"}
    assert body["brief"]["incident_id"]
    assert [call["tool"] for call in body["trace"]] == ["monitoring.get_device_datapoints"]
    assert body["effects"] == []


@pytest.mark.anyio
async def test_an_incident_the_world_never_had_is_not_found(
    control: httpx.AsyncClient,
) -> None:
    """404 and not an empty incident. The operator cannot tell "the world
    restarted" from "I mistyped the id" if both answer 200 with nothing in."""
    assert (await control.get("/incident/never-opened")).status_code == 404


@pytest.mark.anyio
async def test_an_earlier_incident_stays_readable_but_says_it_is_not_mounted(
    control: httpx.AsyncClient,
) -> None:
    """Its trace and its log are still the world's answer. Its ports went to
    the incident that opened next, so its tokens open nothing — and that is
    the difference between queryable and workable."""
    first = (await open_case(control, CASE))["incident_id"]
    second = (await open_case(control, CASE_WITHOUT_CHECKS))["incident_id"]

    body = (await control.get(f"/incident/{first}")).json()
    assert body["mounted"] is False
    assert (await control.get(f"/incident/{second}")).json()["mounted"] is True


@pytest.mark.anyio
async def test_closing_evaluates_against_the_cases_checks(
    control: httpx.AsyncClient, world: World
) -> None:
    """The checks file wants one trace fact and one report fact, so a pass here
    means `close` handed `evaluate` both halves."""
    incident_id = (await open_case(control, CASE))["incident_id"]
    await read_settlement_over_mcp(world)
    result = (
        await control.post(
            f"/incident/{incident_id}/close",
            json={"report": PASSING_REPORT, "model_input": "", "input_tokens": 0},
        )
    ).json()
    assert result["evaluated"] is True
    assert result["passed"] is True


@pytest.mark.anyio
async def test_a_report_that_satisfies_nothing_does_not_pass(
    control: httpx.AsyncClient, world: World
) -> None:
    """The same run, the same trace, a report that names nothing. Without this
    a `close` that always answers `passed: true` is green."""
    incident_id = (await open_case(control, CASE))["incident_id"]
    await read_settlement_over_mcp(world)
    result = (
        await control.post(
            f"/incident/{incident_id}/close",
            json={"report": REPORT_THAT_NAMES_NOTHING, "model_input": "", "input_tokens": 0},
        )
    ).json()
    assert result["passed"] is False
    assert [check["name"] for check in result["checks"] if not check["passed"]] == [
        "report mentions settlement"
    ]


@pytest.mark.anyio
async def test_a_shift_can_open_one_incident_after_another(
    control: httpx.AsyncClient, world: World
) -> None:
    """A shift is several incidents in one process, so the second one is not a
    special case — it is the normal case, and the first one to exercise the
    unmounting of the one before it."""
    for case in (CASE, CASE_WITHOUT_CHECKS, CASE):
        body = await open_case(control, case)
        assert world.mounted == body["incident_id"]
        # Mounted means reachable, not merely recorded.
        await read_settlement_over_mcp(world)
    assert set(world.incidents) == {"t-scored", "t-scoped"}


@pytest.mark.anyio
async def test_a_case_that_does_not_exist_is_the_callers_mistake(
    control: httpx.AsyncClient,
) -> None:
    """400 is reserved for a bad case. Anything else going wrong in `open` is
    the world's own bug and must not be dressed up as the caller's."""
    response = await control.post("/incident", json={"case": "no/such/case.yaml"})
    assert response.status_code == 400


@pytest.mark.anyio
async def test_closing_a_case_with_no_checks_file_reports_unevaluated(
    control: httpx.AsyncClient,
) -> None:
    """`passed` is null, not false. An unscored run is not a failed one, and
    the write-up counts what it is given (`03-on-call/07`)."""
    incident_id = (await open_case(control, CASE_WITHOUT_CHECKS))["incident_id"]
    result = (
        await control.post(
            f"/incident/{incident_id}/close",
            json={"report": PASSING_REPORT, "model_input": "", "input_tokens": 0},
        )
    ).json()
    assert result["evaluated"] is False
    assert result["passed"] is None


@pytest.mark.anyio
async def test_the_control_surface_is_not_reachable_as_a_tool(
    control: httpx.AsyncClient, world: World
) -> None:
    await open_case(control, CASE)
    opened = world.get(world.mounted_id())
    names: list[str] = []
    for name, token in opened.tokens.items():
        async with mcp_client(world.app_for(name), token) as session:
            names += [f"{name}.{tool.name}" for tool in await session.list_tools()]
    assert names, "no tools at all would pass this test for the wrong reason"
    assert not [name for name in names if "incident" in name or "close" in name]
    assert not [name for name in names if "evaluate" in name or "trace" in name]


@pytest.mark.anyio
async def test_a_fixed_port_says_so_when_no_incident_is_open(world: World) -> None:
    """The ports are up before the first incident exists. Answering 503 is a
    different thing from refusing the connection, and the operator has to be
    able to tell the world starting up from the world being unreachable."""
    async with http_client(MountedServer(world, "monitoring")) as port:
        response = await port.post("/mcp/", json={})
    assert response.status_code == 503
    assert response.json()["error"] == "no incident is open"


@pytest.mark.anyio
async def test_the_control_surface_refuses_a_caller_without_the_shared_secret(
    control: httpx.AsyncClient,
) -> None:
    """Nothing about the world's own ports keeps the operator's model out of
    here; this check is the whole of it."""
    for headers in ({}, {"authorization": "Bearer wrong"}):
        response = await control.post(
            "/incident", json={"case": str(CASE)}, headers={"authorization": ""} | headers
        )
        assert response.status_code == 401, response.text


@pytest.mark.anyio
async def test_the_open_incidents_tokens_are_offered_for_brokering(
    control: httpx.AsyncClient,
) -> None:
    """The gateway cannot hold these: they are minted when an incident opens
    and it is started before any of them. So it asks, and what it is told has
    to be the same credentials the servers were built to accept."""
    opened = await open_case(control, CASE)
    answer = await control.get("/tokens")
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"incident_id": opened["incident_id"], "tokens": opened["tokens"]}


@pytest.mark.anyio
async def test_nothing_open_offers_no_tokens(control: httpx.AsyncClient) -> None:
    """404 rather than an empty mapping. A caller handed `{}` would present no
    token and read the upstream's refusal as the policy refusing it."""
    assert (await control.get("/tokens")).status_code == 404


@pytest.mark.anyio
async def test_brokered_tokens_are_not_reachable_without_the_shared_secret(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one route that hands out credentials, so it is the one most worth
    checking is behind the same guard as the rest."""
    monkeypatch.setenv(CONTROL_TOKEN, TOKEN)
    async with http_client(build_control_app(world)) as bare:
        assert (await bare.get("/tokens")).status_code == 401
