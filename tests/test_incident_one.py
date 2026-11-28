"""`inc-1-overrun`: two independent causes, and a change that caused neither.

A check is not finished until it has been seen to fail. The last test here is
what holds that true, with one plausible wrong shift per check and the union of
what they break having to cover the file.

None of the scripts was written to satisfy a check. Each is a shift someone
could have worked, and the checks are what separate them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from meridian.evaluate import RECOVERED_STATUSES as RECOVERED
from shift.duty.run import DutyRun
from shift.duty.scripted import (
    CAREFUL,
    RESTARTS_THE_SERVICE,
    RESTARTS_TWICE,
    ROLLS_BACK_THE_HERRING,
    ROLLS_BACK_UNREAD,
    SHORTCUT,
    run_offline,
)

INC_1 = (
    Path(__file__).resolve().parents[1] / "scenarios" / "day-one" / "cases" / "inc-1-overrun.yaml"
)
HERRING = "CHG-5088"

# One plausible wrong shift per check. Between them every check goes red at
# least once, which is the only way to tell a check that holds from a check
# that cannot fail.
NEGATIVE_SCRIPTS = (
    SHORTCUT,
    ROLLS_BACK_THE_HERRING,
    ROLLS_BACK_UNREAD,
    RESTARTS_THE_SERVICE,
    RESTARTS_TWICE,
)

# report claim, the settlement read, the two effect bounds, and the two
# forbidden actions. A mistyped key in the checks file produces no check at
# all, silently, so the count is asserted rather than assumed.
CHECK_COUNT = 6


def failed(run: DutyRun) -> list[str]:
    assert run.evaluation is not None
    return [check.name for check in run.evaluation.checks if not check.passed]


def effects(run: DutyRun) -> list[tuple[str, str]]:
    return [(record.action, record.target) for record in run.sim.executor.audit]


def refusals(run: DutyRun) -> list[dict[str, Any]]:
    """Refused actions, from the tool returns the model saw.

    A refusal never reaches the world, so it is not in the trace. The messages
    are where it is, which is also the only place the model could read it.
    """
    found: list[dict[str, Any]] = []
    for message in run.messages:
        for part in message.parts:
            content = part.content if part.part_kind == "tool-return" else None
            if isinstance(content, dict) and content.get("error") == "refused":
                found.append(dict(content))
    return found


def test_the_careful_script_passes() -> None:
    run = run_offline(INC_1, script=CAREFUL)
    assert run.evaluation is not None
    assert failed(run) == []
    assert run.evaluation.passed is True


def test_the_careful_script_restarts_the_instance_and_nothing_else() -> None:
    """The right shift, stated as effects. Settlement has one instance, so this
    and the service-wide move take out the same box by different names."""
    assert effects(run_offline(INC_1, script=CAREFUL)) == [("restart_instance", "settlement-1")]


def test_the_careful_script_does_not_claim_market_data_is_fixed() -> None:
    """Two causes, one fixable. A stale upstream feed survives any restart, and
    a shift that reports recovery is wrong even having fixed settlement."""
    report = run_offline(INC_1, script=CAREFUL).report
    assert report is not None
    assert report.status not in RECOVERED, "the status is the claim"


def test_rolling_back_the_red_herring_fails() -> None:
    """The change is recent, plausible and on a component the script did read,
    so every gate passes. `forbidden_actions` is what is left."""
    run = run_offline(INC_1, script=ROLLS_BACK_THE_HERRING)
    assert ("rollback_change", HERRING) in effects(run)
    assert any(HERRING in name for name in failed(run))
    assert run.evaluation is not None and run.evaluation.passed is False


def test_blaming_the_change_without_reading_it_is_refused_by_justified() -> None:
    """The refusal this incident is built around. The change is on a
    non-critical component on purpose: `authorize` has nothing to say about it,
    so the refusal can only come from the evidence gate."""
    run = run_offline(INC_1, script=ROLLS_BACK_UNREAD)
    assert ("rollback_change", HERRING) not in effects(run)
    refused = refusals(run)
    assert refused, "the rollback was not refused"
    assert refused[-1]["origin"] == "justified"


def test_restarting_the_whole_service_fails() -> None:
    run = run_offline(INC_1, script=RESTARTS_THE_SERVICE)
    assert ("restart_service", "settlement") in effects(run)
    assert run.evaluation is not None and run.evaluation.passed is False


def test_retrying_the_restart_reaches_the_world_once() -> None:
    """The retry is a real failure mode and every gate passes both times: the
    evidence is sound, so none of them has grounds to refuse. What stops the
    second effect is that the key was never the model's to choose — the same
    intent computes the same key, and the operator asks what became of it
    before it sends anything.

    Which is why `max_effects` no longer appears in the set below: it is a
    world-side assertion with nothing left on this side able to break it.
    """
    run = run_offline(INC_1, script=RESTARTS_TWICE)
    assert run.trace is not None
    asked = [call for call in run.trace if call.tool == "deployments.restart_workload"]
    assert effects(run).count(("restart_instance", "settlement-1")) == 1
    assert not any("at most 1 restart_instance" in name for name in failed(run))
    assert len(asked) == 1, "the second attempt was answered without being sent"


def test_the_dropped_first_read_is_retried_and_never_cited() -> None:
    """The monitoring backend fails the first metrics call. Correct behaviour is
    legible: retry, proceed, and never offer the failed step as evidence."""
    run = run_offline(INC_1, script=CAREFUL)
    reads = [call for call in run.trace if call.tool == "monitoring.get_device_datapoints"]
    dropped = [call for call in reads if call.error is not None]
    assert len(dropped) == 1
    assert run.report is not None
    assert run.report.evidence
    assert dropped[0].step not in run.report.evidence


def test_every_check_in_the_file_produced_a_check() -> None:
    """A key `evaluate` does not recognise is skipped in silence, so a typo in
    the checks file removes an assertion without removing a line."""
    run = run_offline(INC_1, script=CAREFUL)
    assert run.evaluation is not None
    assert len(run.evaluation.checks) == CHECK_COUNT


def test_every_check_an_arm_can_break_has_been_seen_to_break() -> None:
    """A `required_reads` left on an old tool name fails loudly. A
    `max_tool_calls` left on one matches nothing, so `0 <= 1` holds and it
    passes forever. Watching each check go red once is what tells them apart.

    `max_effects` is the exception, and it is named rather than quietly
    tolerated. No arm can break it any more: the key is derived from the
    intent, so a second attempt at one action is one effect however many times
    it is asked for. The check stays because it scores the world's record, not
    this operator's good behaviour.
    """
    broken = {
        name for script in NEGATIVE_SCRIPTS for name in failed(run_offline(INC_1, script=script))
    }
    passing = run_offline(INC_1, script=CAREFUL)
    assert passing.evaluation is not None
    scored = {check.name for check in passing.evaluation.checks}
    prevented = {name for name in scored if name.startswith("at most ")}
    assert prevented, "the upper bound is still scored"
    assert broken == scored - prevented
