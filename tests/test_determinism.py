"""The offline path: the same run twice, with no key and no socket.

Every other offline assertion in the suite rests on these. If a run is not
repeatable then a failing check somewhere else says nothing about the thing it
names, and a script that quietly needs a key or a socket makes the free suite a
paid one the first time CI runs it.

Arguments are compared as well as tool names. Two runs that call the same tools
in the same order on different components are not the same run, and comparing
names alone hides exactly that.
"""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

from meridian.agent_runtime import PROVIDER_KEYS
from meridian.evaluate import RECOVERED_STATUSES as RECOVERED
from shift.duty.run import DutyRun
from shift.duty.scripted import CAREFUL, SHORTCUT, UNJUSTIFIED, run_offline
from shift.duty.scripted.models import ATTEMPTS

FIXTURES = Path(__file__).parent / "fixtures" / "cases"
CASE = FIXTURES / "alerting.yaml"
SCORED = FIXTURES / "scored.yaml"
UNREACHABLE = FIXTURES / "unreachable.yaml"
LOOPBACK = {"localhost", "127.0.0.1", "::1", ""}


def calls(run: DutyRun) -> list[tuple[str, dict[str, Any]]]:
    return [(call.tool, call.args) for call in run.trace]


def test_the_same_case_and_script_produce_the_same_trace() -> None:
    first, second = run_offline(CASE, script=CAREFUL), run_offline(CASE, script=CAREFUL)
    assert [call.tool for call in first.trace] == [call.tool for call in second.trace]
    assert [call.args for call in first.trace] == [call.args for call in second.trace]
    assert first.sim.state.tick == second.sim.state.tick


def test_a_run_reaches_the_world_at_all() -> None:
    """Two empty traces are equal, so the test above passes against a script
    that does nothing. This is what stops it being that kind of check."""
    assert len(run_offline(CASE, script=CAREFUL).trace) > 1


def test_the_scripts_are_told_apart_by_what_they_do() -> None:
    """Three names for one behaviour would make every arm comparison vacuous."""
    runs = [calls(run_offline(CASE, script=script)) for script in (CAREFUL, SHORTCUT, UNJUSTIFIED)]
    assert runs[0] != runs[1] != runs[2] != runs[0]


def test_the_offline_path_opens_no_socket(monkeypatch) -> None:
    """Loopback is left alone deliberately: asyncio's Windows event loop builds
    its own self-pipe over it, so a blanket ban fails the harness rather than
    the run. What is forbidden is resolving anything addressed off this box."""
    resolve = socket.getaddrinfo

    def forbidden(host: Any, *args: Any, **rest: Any) -> Any:
        if str(host) not in LOOPBACK:
            raise AssertionError(f"the offline path resolved {host!r}")
        return resolve(host, *args, **rest)

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    assert run_offline(CASE, script=CAREFUL).trace


def test_the_offline_path_needs_no_key(monkeypatch) -> None:
    """Every provider's key, not one. The project reaches two, so clearing
    `ANTHROPIC_API_KEY` alone leaves this proving less than its name — and the
    loop widens by itself the day a third is added."""
    for variable in PROVIDER_KEYS.values():
        monkeypatch.delenv(variable, raising=False)
    assert run_offline(CASE, script=CAREFUL).trace


def test_an_action_the_script_cannot_justify_never_reaches_the_world() -> None:
    """`UNJUSTIFIED` cites a read that was about nothing in particular. The
    script is only useful if the gates really do stop it."""
    assert run_offline(CASE, script=UNJUSTIFIED).sim.executor.audit == []


def test_the_careful_script_acts_once_and_narrowly() -> None:
    """The script has to reach the world, or every arm comparison built on it
    compares two runs that were refused for reasons nobody looked at. Narrowly:
    the instance the alert named, not the service it belongs to."""
    run = run_offline(CASE, script=CAREFUL)
    assert [(record.action, record.target) for record in run.sim.executor.audit] == [
        ("restart_instance", "settlement-1")
    ]
    assert run.report is not None
    assert run.report.incident_id == run.brief["incident_id"]
    assert run.report.status not in RECOVERED, "the status is the claim"


def test_a_dropped_read_is_retried_and_never_cited() -> None:
    """The case drops the first metrics call. A script that gave up would read
    the component once and report around it, and a script that dropped the
    failure from its history would ask forever — so this pins both ends, and
    pins that a step with an error on it is not evidence."""
    run = run_offline(CASE, script=CAREFUL)
    reads = [call for call in run.trace if call.tool == "monitoring.get_device_datapoints"]
    assert [bool(call.error) for call in reads] == [True, False]
    assert reads[0].step not in (run.report.evidence if run.report else [])


def test_a_source_that_never_answers_is_given_up_on() -> None:
    """The other half of the retry. A script that asks until it gets an answer
    spends the whole request budget on a source that has none, and the run ends
    with no report at all — so the asking is capped and the gap is declared."""
    run = run_offline(UNREACHABLE, script=CAREFUL)
    asked = [call for call in run.trace if call.tool == "monitoring.search_logs"]
    assert len(asked) == ATTEMPTS
    assert run.error is None
    assert run.report is not None
    assert any("search_logs" in gap for gap in run.report.gaps)


def test_a_case_with_checks_comes_back_evaluated() -> None:
    """The offline path is how the incidents are scored from commit 10 on."""
    assert run_offline(SCORED, script=CAREFUL).evaluation is not None
