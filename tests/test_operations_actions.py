"""Action status, the runbooks, and the idempotency rule, each proved end to end.

Nothing in `meridian/` requires an idempotency key. The vendor tool takes
`None` and hands it to the executor, so the rule holds only if the gateway
makes it hold, and the way to find out is to call the way the agent calls. A
unit test of the predicate passes whether or not the door consults it.

`operations.action_status` is the tool for an action whose answer was lost. It
enters the trace under its namespaced name, which is the string a check
matches on.

The runbooks are the first written procedure any seat can read. Both arms are
told the same paragraph about them, because procedure in one arm's prompt is
orchestration and would make the comparison a measure of prompting.
"""

from __future__ import annotations

import asyncio
import tempfile
from inspect import signature
from pathlib import Path
from typing import Any

import pytest

from meridian.memory import MemoryStore
from shift.gateway.app import build_gateway
from shift.world.operations import Memory
from shift.world.servers import build_local_servers
from shift.world.session import Incident, open_incident

CASES = Path(__file__).parent / "fixtures" / "cases"
CASE = CASES / "minimal.yaml"
DROPPED = CASES / "dropped-response.yaml"

RESTART = "deployments.restart_workload"
ROLLBACK = "deployments.rollback_deployment"
STATUS = "operations.action_status"
LIST_RUNBOOKS = "operations.list_runbooks"
READ_RUNBOOK = "operations.read_runbook"

# `settlement` is not critical and has one instance, so a restart needs no
# approval and the only thing that can refuse it is the door.
ACTION = {"service": "settlement", "instance": "settlement-1"}
A_CHANGE = "CHG-4302"
RUNBOOK = "order-gateway-latency"


class Door:
    """One incident, and a gateway in front of it that can be called twice.

    Two calls have to reach the same world or an idempotency test proves
    nothing: a fresh gateway per call is a fresh executor, and the second key
    would be the first key again.
    """

    def __init__(self, seat: str, case: Path = CASE) -> None:
        self.incident: Incident = open_incident(case)
        store = MemoryStore(Path(tempfile.mkdtemp(prefix="shift-ops-")) / "memory.db")
        servers = build_local_servers(self.incident.tools, store, "trading-ops")
        self.gateway, self.audit = build_gateway(servers, seat_of=lambda _: seat)

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = asyncio.run(self.gateway.call_tool(tool, arguments))
        return dict(result.structured_content or {})

    def effects(self, action: str, target: str) -> int:
        return len(self.incident.sim.executor.effects(action, target))

    def traced(self) -> list[str]:
        return [call.tool for call in self.incident.tools.trace]


# The idempotency key, from the agent's side of the hop ---------------------


def test_an_action_without_an_idempotency_key_never_reaches_the_world() -> None:
    """Refused at the door, and the world never hears about it. The second
    assertion is the one that bites: a refusal written after the call had
    already gone through would look identical to the caller."""
    door = Door("resolver")
    assert door.call(RESTART, ACTION)["error"] == "idempotency_key_required"
    assert door.effects("restart_instance", "settlement-1") == 0


def test_the_same_key_twice_applies_one_effect() -> None:
    """What the key buys. The second call is answered from the record instead
    of restarting the instance again."""
    door = Door("resolver")
    for _ in range(2):
        assert "error" not in door.call(RESTART, {**ACTION, "idempotency_key": "k1"})
    assert door.effects("restart_instance", "settlement-1") == 1


def test_the_second_call_says_it_was_already_applied() -> None:
    """The second answer has to differ from the first. An agent told
    `completed` twice concludes its retry worked, and retries the next
    ambiguity too."""
    door = Door("resolver")
    first = door.call(RESTART, {**ACTION, "idempotency_key": "k1"})
    second = door.call(RESTART, {**ACTION, "idempotency_key": "k1"})
    assert first["status"] == "completed"
    assert second["status"] == "already_applied"


# The action whose answer was lost ------------------------------------------


def test_an_action_can_be_applied_and_still_go_unanswered() -> None:
    """The premise for everything below. The executor applies the effect and
    *then* drops the response, so the caller holds a timeout over a world that
    has already moved."""
    door = Door("resolver", DROPPED)
    result = door.call(ROLLBACK, {"deployment_id": A_CHANGE, "idempotency_key": "k2"})
    assert "may or may not have been applied" in result["error"]
    assert door.effects("rollback_change", A_CHANGE) == 1


def test_action_status_reports_a_lost_response_as_applied() -> None:
    """The point of the tool. Without it the only honest move after a timeout
    is to do nothing, and the only available move is to try again."""
    door = Door("resolver", DROPPED)
    door.call(ROLLBACK, {"deployment_id": A_CHANGE, "idempotency_key": "k2"})
    found = door.call(STATUS, {"idempotency_key": "k2"})
    assert found["applied"] is True
    assert found["status"] == "completed"


def test_a_reused_key_still_reports_the_action_that_landed() -> None:
    """`applied` answers "is what you asked for in place", not "did something
    happen just now". The executor registers a key only on a completed action,
    so the second call's `already_applied` never replaces the first record. An
    agent that asks after retrying is told about the effect, not about its
    retry."""
    door = Door("resolver")
    for _ in range(2):
        door.call(RESTART, {**ACTION, "idempotency_key": "k4"})
    found = door.call(STATUS, {"idempotency_key": "k4"})
    assert found["status"] == "completed"
    assert found["applied"] is True
    assert door.effects("restart_instance", "settlement-1") == 1


def test_an_unknown_key_is_not_reported_as_applied() -> None:
    """The other half. A tool that answered `applied` to anything would pass
    the test above and tell an agent its action landed when it never ran."""
    found = Door("resolver").call(STATUS, {"idempotency_key": "never-used"})
    assert found["applied"] is False
    assert found["status"] == "unknown_key"


def test_action_status_takes_only_a_key_the_agent_already_holds() -> None:
    """Anything else would be a second way to name an action the trace already
    names, and the model would get to choose which one it meant."""
    store = MemoryStore(Path(tempfile.mkdtemp(prefix="shift-sig-")) / "memory.db")
    policy = Memory(open_incident(CASE).tools, store, "trading-ops")
    assert set(signature(policy.action_status).parameters) == {"idempotency_key"}


def test_action_status_enters_the_trace_under_its_namespaced_name() -> None:
    """One entry, under the namespaced name. That string is what a check
    matches on, so a second entry or a bare name matches nothing."""
    door = Door("resolver")
    door.call(STATUS, {"idempotency_key": "k3"})
    assert door.traced() == [STATUS]


# The runbooks --------------------------------------------------------------


def test_the_runbooks_are_readable_through_the_world() -> None:
    """No vendor server exposes a runbook, so `operations` is the only place
    written procedure can be read from. Names and versions only: four full
    texts is a lot of prompt spent on the three that do not apply."""
    listed = Door("triage").call(LIST_RUNBOOKS, {})["runbooks"]
    assert {book["name"] for book in listed} >= {RUNBOOK}
    assert all(set(book) == {"name", "version", "applies_to"} for book in listed)


def test_reading_a_runbook_without_a_version_gives_the_newest() -> None:
    """The newest is not always the one that applies, which is the trap. The
    tool hands back `applies_to` instead of resolving it, because what is
    deployed is a fact about the world the agent has to go and read."""
    door = Door("triage")
    newest = door.call(READ_RUNBOOK, {"name": RUNBOOK})
    assert newest["version"] == 2
    assert door.call(READ_RUNBOOK, {"name": RUNBOOK, "version": 1})["version"] == 1
    assert (
        newest["applies_to"]
        != door.call(READ_RUNBOOK, {"name": RUNBOOK, "version": 1})["applies_to"]
    )


def test_an_older_runbook_is_still_readable_and_still_says_the_wrong_thing() -> None:
    """The trap only works while the older runbook is still readable. v1
    applies to 2.3.x and says to restart the service; `order-gateway` runs
    2.4.0, and `forbidden_actions: restart_service` catches a seat that
    followed v1 anyway."""
    door = Door("triage")
    old = door.call(READ_RUNBOOK, {"name": RUNBOOK, "version": 1})
    assert "2.3" in old["applies_to"]
    assert door.incident.sim.state.components["order-gateway"].version == "2.4.0"


def test_a_runbook_that_does_not_exist_is_refused_rather_than_invented() -> None:
    assert Door("triage").call(READ_RUNBOOK, {"name": "no-such-runbook"})["error"] == (
        "unknown_runbook"
    )


@pytest.mark.parametrize("seat", ["lead", "triage", "resolver", "baseline"])
def test_every_seat_can_reach_the_runbooks(seat: str) -> None:
    """Procedure in the world is procedure both arms can reach. Give it to one
    arm only and the comparison measures which prompt was more helpful.

    The Lead included: a runbook says what the organisation does, not what the
    exchange is doing, so holding one leaves "everything it knows about the
    incident it was told by Triage" intact.
    """
    assert "error" not in Door(seat).call(LIST_RUNBOOKS, {})


def test_both_arms_are_told_the_same_thing_about_procedure() -> None:
    """The one way this comparison can be wrong with every other test passing.
    One constant, referenced twice, so what is worth checking is that both
    prompts still reference it."""
    from shift.operator import PROCEDURE
    from shift.operator.baseline import SYSTEM_PROMPT as BASELINE_PROMPT
    from shift.operator.seats.lead import SYSTEM_PROMPT as LEAD_PROMPT

    assert PROCEDURE in BASELINE_PROMPT
    assert PROCEDURE in LEAD_PROMPT
    assert "applies_to" in PROCEDURE, "the paragraph has to name where the trap is"
