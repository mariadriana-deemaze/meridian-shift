"""Coming back after the operator is killed, holding nothing but an id.

Almost nothing has to be re-established, and that is the point. The key is
derived from the action and the target, so the resumed operator computes the
same one the dead process did and asks the world what became of it. Nothing is
handed over, nothing is stored, and the model cannot skip the check because the
check is Python.

The one thing that cannot be recomputed is the evidence. `justified` reads step
numbers off the mirror, and the mirror went with the process.

What the control route answers is pinned in `tests/test_world_control.py`. What
the key buys per action is pinned in `tests/test_incident_one.py`.
"""

from __future__ import annotations

from typing import Any

import pytest

from shift.duty.run import standing
from shift.operator.client import TraceMirror
from shift.operator.gates import justified
from shift.operator.reconcile import already_applied, intent_key, reconciled

A_READ = "monitoring.get_device_datapoints"
ROLLBACK = "deployments.rollback_deployment"

TRACE = [
    {"step": 1, "tool": A_READ, "args": {"device": "settlement"}, "error": None},
    {"step": 2, "tool": ROLLBACK, "args": {"deployment_id": "CHG-4302"}, "error": "timeout"},
    # Named in its answer and not in its arguments, which is how an alert
    # lookup reads. `justified` accepts it, so a rebuilt mirror has to keep it.
    {
        "step": 3,
        "tool": "monitoring.get_alert",
        "args": {"alert_id": "ALR-1004"},
        "result": {"device": "settlement", "instance": "settlement-1"},
        "error": None,
    },
]

LOST = {"error": "No response from the executor for rollback_change (timeout)."}


class Answer:
    def __init__(self, status_code: int, body: Any) -> None:
        self.status_code = status_code
        self._body = body

    def json(self) -> Any:
        return self._body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise AssertionError(self._body)


class Control:
    """A control surface that answers one canned thing, for `standing` alone."""

    def __init__(self, answer: Answer) -> None:
        self.answer = answer

    def get(self, path: str) -> Answer:
        return self.answer


def door(answers: dict[str, Any], asked: list[str] | None = None) -> Any:
    """A gateway that answers `operations.action_status` and records the asking."""

    async def call(tool: str, arguments: dict[str, Any]) -> Any:
        if asked is not None:
            asked.append(tool)
        return answers.get(arguments.get("idempotency_key", ""), {"status": "unknown_key"})

    return call


# The key ------------------------------------------------------------------


def test_the_same_intent_computes_the_same_key_in_any_process() -> None:
    """The whole of what makes resuming cheap. A key the model chose could not
    be recomputed, so a restarted operator would have to be told the keys it
    picked last time — read out of the log, carried in a prompt, and trusted
    to be checked."""
    assert intent_key("restart_instance", "settlement-1") == "restart_instance:settlement-1"
    assert intent_key("restart_instance", "settlement-1") == intent_key(
        "restart_instance", "settlement-1"
    )


def test_the_key_names_the_action_the_worlds_log_names() -> None:
    """Not the tool that carried it. `restart_workload` appears nowhere in the
    action log, so a key naming it is a key nobody reading the log can match
    to the record it refers to."""
    from meridian.actions import ACTIONS

    for action in ACTIONS:
        assert intent_key(action, "settlement-1").partition(":")[0] in ACTIONS
    assert "restart_workload" not in ACTIONS


# Asking before acting -----------------------------------------------------


@pytest.mark.anyio
async def test_an_action_that_already_landed_is_answered_not_repeated() -> None:
    key = intent_key("restart_instance", "settlement-1")
    found = await already_applied(
        door({key: {"status": "completed", "applied": True, "action_id": "ACT-001"}}), key
    )
    assert found is not None
    assert found["status"] == "already_done"
    assert found["idempotency_key"] == key


@pytest.mark.anyio
async def test_an_action_that_never_landed_is_not_held_back() -> None:
    """The other half. A check that answered `already_done` to anything would
    pass the test above and stop the arm doing any work at all."""
    key = intent_key("restart_instance", "settlement-1")
    assert await already_applied(door({}), key) is None


@pytest.mark.anyio
async def test_a_door_that_cannot_answer_does_not_hold_the_action_back() -> None:
    """A question that failed is not evidence that nothing happened. Refusing
    to act on it would strand the incident, and the key keeps the action to one
    effect whether or not the question got through."""

    async def broken(tool: str, arguments: dict[str, Any]) -> Any:
        raise RuntimeError("the door is not there")

    assert await already_applied(broken, "k") is None


# Reconciling a lost answer ------------------------------------------------


@pytest.mark.anyio
async def test_a_lost_answer_is_replaced_by_what_the_world_says() -> None:
    """A timeout does not say whether the action happened, and the two truths
    call for opposite next moves — so it gets asked rather than guessed."""
    found = await reconciled(door({"k": {"status": "completed", "applied": True}}), "k", LOST)
    assert found["reconciled_after_timeout"] is True
    assert found["status"] == "completed"


@pytest.mark.anyio
async def test_an_ordinary_result_is_handed_back_untouched() -> None:
    """And nothing is asked. A reconcile on every call would double the
    question count in the trace for no answer anyone needed."""
    asked: list[str] = []
    result = {"status": "completed", "step": 7}
    assert await reconciled(door({}, asked), "k", result) == result
    assert asked == []


# The evidence, which cannot be recomputed ---------------------------------


def test_the_rebuilt_mirror_lets_the_resumed_arm_cite_what_it_read() -> None:
    """The second assertion is what being killed leaves behind: an empty
    mirror refuses an action for citing a read that really happened."""
    rebuilt = TraceMirror.rebuilt(TRACE)
    assert justified("restart_instance", "settlement-1", [1], rebuilt, "settlement").allowed
    assert not justified(
        "restart_instance", "settlement-1", [1], TraceMirror(), "settlement"
    ).allowed


def test_a_read_named_only_in_its_answer_survives_the_restart() -> None:
    """`get_alert` names its device in the answer, never in the arguments. A
    mirror rebuilt without answers gates a resumed incident more strictly than
    a fresh one: the same read, cited the same way, refused for no reason but
    the restart."""
    rebuilt = TraceMirror.rebuilt(TRACE)
    verdict = justified("restart_instance", "settlement-1", [3], rebuilt, "settlement")
    assert verdict.allowed is True, verdict.reason


def test_a_read_that_failed_before_the_restart_is_still_not_evidence() -> None:
    """The mirror is rebuilt, not laundered. `evaluate` counts a read only
    when it did not error, so a mirror that forgot which calls failed would
    have the arm citing steps its own scorer refuses."""
    rebuilt = TraceMirror.rebuilt(TRACE)
    assert not justified("rollback_change", "CHG-4302", [2], rebuilt, "market-data").allowed


# What cannot be resumed ---------------------------------------------------


def test_an_incident_the_world_never_had_is_a_key_error() -> None:
    """Review focus. If state ever moved operator-side this would start
    working, and the claim the rest of this rests on would be false.

    `KeyError` and not a class of our own: `World.get` raises it and the
    control surface answers 404, so this is the same failure having crossed a
    network.
    """
    with pytest.raises(KeyError):
        standing(Control(Answer(404, {"error": "no such incident"})), "never-opened")


def test_an_incident_whose_ports_were_taken_cannot_be_resumed() -> None:
    """Queryable and workable are different. An earlier incident keeps its
    trace and its log, but the next one took its ports, so its tokens open
    nothing — and handing them back would read as a credential problem."""
    stale = Answer(200, {"incident_id": "t-old", "mounted": False, "trace": [], "tokens": {}})
    with pytest.raises(KeyError, match="no longer served"):
        standing(Control(stale), "t-old")
