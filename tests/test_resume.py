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


# The ceiling on a resumed run --------------------------------------------


class Spent:
    """A run's aggregate usage, which is what the resumed run records."""

    def __init__(self, requests: int = 1, *, output: int | None = 7, cost: Any = None) -> None:
        self.requests = requests
        self.input_tokens = 40
        self.output_tokens = output
        self.cost = cost


class Agent:
    """An agent that records the limits it was handed and returns nothing."""

    def __init__(self, seen: dict[str, Any], spent: Spent | None = None) -> None:
        self.seen = seen
        self.spent = spent if spent is not None else Spent()

    def run_sync(self, prompt: str, **kwargs: Any) -> Any:
        self.seen.update(kwargs)
        return type(
            "Result",
            (),
            {"all_messages": lambda self: [], "output": None, "usage": self.spent},
        )()


def arm_module(seen: dict[str, Any], seat: str) -> Any:
    built: dict[str, Any] = {}

    def build_toolsets(deps: Any, *rest: Any) -> list[Any]:
        built["budgets"] = dict(getattr(deps, "budgets", {}) or {})
        return []

    return type(
        "Module",
        (),
        {
            "SEAT": seat,
            "build_agent": staticmethod(lambda model: Agent(seen)),
            "build_prompt": staticmethod(lambda brief, deps: "go"),
            "build_toolsets": staticmethod(build_toolsets),
            "built": built,
        },
    )


@pytest.mark.parametrize(
    ("arm", "seat", "cap"),
    [("baseline", "baseline", 60), ("harness", "lead", 60)],
)
def test_a_resumed_run_is_bounded_by_its_arms_ceiling(
    monkeypatch: pytest.MonkeyPatch, arm: str, seat: str, cap: int
) -> None:
    """A resumed run carried no `usage_limits` at all. The incident it rejoins
    is one the world still has open, so a model that starts looping there
    spends until somebody notices — on the one path that is always live."""
    from shift.duty import run as duty_run

    seen: dict[str, Any] = {}
    monkeypatch.setattr(duty_run, "import_module", lambda name: arm_module(seen, seat))
    duty_run._drive(arm, "scripted", {}, {}, {"incident_id": "t-1"})  # type: ignore[arg-type]

    assert seen["usage_limits"].request_limit == cap


def test_a_resumed_run_records_the_ceiling_it_ran_under(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from shift.duty import run as duty_run

    monkeypatch.setattr(duty_run, "import_module", lambda name: arm_module({}, "baseline"))
    _, usage = duty_run._drive("baseline", "scripted", {}, {}, {})  # type: ignore[arg-type]
    assert usage["request_limit"] == duty_run.MAX_REQUESTS


def test_a_resumed_run_records_both_directions_of_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Off the run's own usage rather than summed over its messages: the
    messages hold only the top-level run, so a resumed harness undercounted
    by exactly the fan-out — and output was not recorded at all."""
    from shift.duty import run as duty_run

    monkeypatch.setattr(duty_run, "import_module", lambda name: arm_module({}, "baseline"))
    _, usage = duty_run._drive("baseline", "scripted", {}, {}, {})  # type: ignore[arg-type]
    assert usage["input_tokens"] == 40
    assert usage["output_tokens"] == 7


def test_a_resumed_harness_gives_its_seats_the_budgets_a_fresh_run_would(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without them `_budget` falls back to a flat default for every seat, so
    the resumed Lead ran under a tighter cap than a fresh one and the Resolver
    under a looser."""
    from shift.duty import run as duty_run

    module = arm_module({}, "lead")
    monkeypatch.setattr(duty_run, "import_module", lambda name: module)
    duty_run._drive("harness", "scripted", {}, {}, {})  # type: ignore[arg-type]
    assert module.built["budgets"] == duty_run.SHIFT_BUDGETS


def test_a_resume_that_runs_out_says_the_incident_is_still_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bounding the run created this exit, so it has to be worth reading. The
    world keeps the trace and the incident stays open, which makes running out
    a reason to resume again rather than a lost incident."""
    import httpx2
    from pydantic_ai.exceptions import UsageLimitExceeded

    from shift.duty import run as duty_run

    class NoClient:
        def __init__(self, **kwargs: Any) -> None: ...

        def __enter__(self) -> Any:
            return self

        def __exit__(self, *rest: Any) -> None:
            return None

    def out_of_budget(*args: Any, **kwargs: Any) -> Any:
        raise UsageLimitExceeded("exceeded the request_limit of 60")

    monkeypatch.setattr(httpx2, "Client", NoClient)
    monkeypatch.setattr(duty_run, "standing", lambda *a: {"trace": [], "tokens": {}, "brief": {}})
    monkeypatch.setattr(duty_run, "_drive", out_of_budget)
    monkeypatch.setattr(duty_run, "_describer", lambda *a: lambda *rest: None)

    with pytest.raises(SystemExit, match="left open") as stopped:
        duty_run.resume("inc-3-lost-answer", arm="baseline", model="scripted", endpoints={})

    assert "inc-3-lost-answer" in str(stopped.value)
    assert "request_limit of 60" in str(stopped.value)


def test_an_incident_whose_ports_were_taken_cannot_be_resumed() -> None:
    """Queryable and workable are different. An earlier incident keeps its
    trace and its log, but the next one took its ports, so its tokens open
    nothing — and handing them back would read as a credential problem."""
    stale = Answer(200, {"incident_id": "t-old", "mounted": False, "trace": [], "tokens": {}})
    with pytest.raises(KeyError, match="no longer served"):
        standing(Control(stale), "t-old")
