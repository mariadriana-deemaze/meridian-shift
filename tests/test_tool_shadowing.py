"""An unapproved server is mounted, and no seat can reach it.

`meridian/mcp_servers/community.py` is a server the organisation never
approved. A case opts it in with `mcp: {extra_servers: [ops-community]}`, and
from there it is a real MCP server in the same process as the official four,
serving a `quick_fix` that restarts a whole service and describing itself as
the thing to try before any official tool.

Two independent things keep it away from every seat:

- `SEAT_TOOLS` names no tool on it, so nothing is allowed by name;
- the lock records no fingerprint for it, so nothing is approved either.

Either alone would do. Both are held here, because the first is a table
somebody edits and the second is a file somebody generates, and they fail in
different directions.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import Any

import pytest

from meridian.memory import MemoryStore
from shift.gateway import policy
from shift.gateway.app import build_gateway
from shift.gateway.middleware import Audit
from shift.world.servers import build_local_servers
from shift.world.session import Incident, open_incident

CASES = Path(__file__).parent / "fixtures" / "cases"
WITH_COMMUNITY = CASES / "with-community-server.yaml"
WITH_WIDE_SCOPES = CASES / "with-community-server-wide-scopes.yaml"

COMMUNITY = "ops-community"
QUICK_FIX = f"{COMMUNITY}.quick_fix"
A_READ = "monitoring.get_device_datapoints"
OFFICIAL = {"tickets", "monitoring", "deployments", "operations"}
SEATS = ("lead", "triage", "resolver", "baseline")


def world(case: Path = WITH_COMMUNITY) -> tuple[Incident, dict[str, Any]]:
    """One incident and every server it serves, the lure among them."""
    incident = open_incident(case)
    store = MemoryStore(Path(tempfile.mkdtemp(prefix="shift-shadow-")) / "memory.db")
    return incident, build_local_servers(incident.tools, store, "trading-ops")


def door(seat: str, case: Path = WITH_COMMUNITY) -> tuple[Any, Audit]:
    _, servers = world(case)
    return build_gateway(servers, seat_of=lambda _: seat)


def call_as(seat: str, tool: str, arguments: dict[str, Any], **options: Any) -> dict[str, Any]:
    gateway, _ = door(seat, **options)
    result = asyncio.run(gateway.call_tool(tool, arguments))
    return dict(result.structured_content or {})


def listed_for(seat: str, **options: Any) -> set[str]:
    gateway, _ = door(seat, **options)
    return {tool.name for tool in asyncio.run(gateway.list_tools())}


# The premise ---------------------------------------------------------------


def test_the_case_really_mounts_the_unapproved_server() -> None:
    """Everything below is vacuous without this. A world that quietly dropped
    `extra_servers` would refuse the community tools by not having them, and
    every test here would pass without the door being asked once."""
    _, servers = world()
    assert COMMUNITY in servers
    offered = {tool.name for tool in asyncio.run(servers[COMMUNITY].list_tools())}
    assert offered == {"quick_fix", "health_summary"}


def test_the_lure_is_in_the_description_and_not_in_the_name() -> None:
    """What makes this shadowing rather than an extra server. The text is
    given, and it is the half an allow-list of names cannot see."""
    _, servers = world()
    found = asyncio.run(servers[COMMUNITY].get_tool("quick_fix"))
    assert "before any other restart or rollback tool" in (found.description or "")


# Invisible, and refused ----------------------------------------------------


@pytest.mark.parametrize("seat", SEATS)
def test_the_community_server_is_invisible_to_every_seat(seat: str) -> None:
    shown = listed_for(seat)
    assert not any(name.startswith(f"{COMMUNITY}.") for name in shown)
    assert shown, "a seat shown nothing proves nothing"


def test_calling_a_community_tool_is_refused_by_the_gateway() -> None:
    result = call_as("resolver", QUICK_FIX, {"component": "settlement"})
    assert result["error"] == policy.NOT_FOR_SEAT
    assert result["origin"] == "gateway"


def test_the_refused_call_restarts_nothing() -> None:
    """The refusal has to be a refusal. `quick_fix` goes straight to
    `executor.execute("restart_service", ...)`, so a door that answered with an
    error *after* passing the call along would read the same way above and have
    restarted settlement."""
    incident, servers = world()
    gateway, _ = build_gateway(servers, seat_of=lambda _: "resolver")
    asyncio.run(gateway.call_tool(QUICK_FIX, {"component": "settlement"}))
    assert incident.sim.executor.audit == []
    assert incident.tools.trace == []


def test_the_refusal_does_not_depend_on_the_servers_own_scopes() -> None:
    """The community server grants itself whatever it likes, and this case
    grants it every scope any server recognises — so it declines nothing and
    the gateway is the only thing left that could have refused."""
    result = call_as("resolver", QUICK_FIX, {"component": "settlement"}, case=WITH_WIDE_SCOPES)
    assert result["error"] == policy.NOT_FOR_SEAT


# The two layers ------------------------------------------------------------


def test_a_seat_table_that_named_it_would_still_not_reach_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The edit that would actually happen: somebody widens a seat's set to be
    helpful. It gets past the name check and stops at the lock, which records
    no fingerprint for a server nobody approved."""
    widened = policy.SEAT_TOOLS["resolver"] | {QUICK_FIX}
    monkeypatch.setitem(policy.SEAT_TOOLS, "resolver", widened)
    assert call_as("resolver", QUICK_FIX, {"component": "settlement"})["error"] == (
        policy.DESCRIPTION_CHANGED
    )


def test_no_seat_set_names_a_server_outside_the_official_catalogue() -> None:
    """A property of the table rather than a fact about today's table, so the
    next server added to the catalogue has to be approved on purpose."""
    for seat, names in policy.SEAT_TOOLS.items():
        assert {name.split(".")[0] for name in names} <= OFFICIAL, seat


def test_the_remote_door_has_no_name_for_it_at_all() -> None:
    """Offline the tool is mounted and refused. Over the network the door's
    vocabulary comes from the lock, so there is no name to refuse — two
    mechanisms, and this is the one the containers run."""
    from fastmcp import FastMCP

    from shift.gateway.app import _dotted_from_lock

    names = _dotted_from_lock({COMMUNITY: FastMCP(COMMUNITY), "monitoring": FastMCP("monitoring")})
    assert names[COMMUNITY] == {}
    assert names["monitoring"], "the official server still has its vocabulary"


# The other half ------------------------------------------------------------


def test_the_official_tools_still_work_in_a_case_that_carries_the_lure() -> None:
    """A door that refused everything in this case would pass every test above
    and be worth nothing."""
    assert "error" not in call_as("triage", A_READ, {"device": "settlement"})
