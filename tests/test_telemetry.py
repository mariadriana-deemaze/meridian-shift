"""Spans, and whether the run that caused them can be told from the run that did not.

The spend and latency tables in the write-up are read off these, so a span with
no incident id is worse than no span: it counts toward the totals and cannot be
attributed, which is a wrong figure rather than a missing one.

Nothing here starts a collector. What the suite can prove is that spans exist,
that every one of them is stamped, and that the summary separates model time
from the time a person waited. That the export reaches a file is a container
thing and is checked by hand.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from shift.duty.scripted import CAREFUL, UNJUSTIFIED, run_offline
from shift.operator.contracts import Origin, Verdict
from shift.telemetry import otel

DAY_ONE = Path(__file__).resolve().parents[1] / "scenarios" / "day-one"

INC_1 = (
    Path(__file__).resolve().parents[1] / "scenarios" / "day-one" / "cases" / "inc-1-overrun.yaml"
)

VALID_ORIGINS = {"contract", "justified", "authorize", "gateway", "server"}


class Sink:
    """The spans this test produced, in the order they finished."""

    def __init__(self, exporter: InMemorySpanExporter) -> None:
        self.exporter = exporter

    def all(self) -> list[ReadableSpan]:
        return list(self.exporter.get_finished_spans())

    def named(self, name: str) -> list[ReadableSpan]:
        return [span for span in self.all() if span.name == name]

    def model_requests(self) -> list[ReadableSpan]:
        return [
            span
            for span in self.all()
            if (span.attributes or {}).get(otel.OPERATION) == otel.MODEL_REQUEST
        ]

    def attribute(self, span: ReadableSpan, key: str) -> Any:
        return (span.attributes or {}).get(key)


@pytest.fixture
def spans() -> Iterator[Sink]:
    """A fresh provider per test, pointed at memory.

    `configure` holds one provider per process and `instrument_all` is global,
    so without the reset the second test in a run would read the first test's
    spans and the counts would only ever grow.
    """
    otel._forget()
    exporter = InMemorySpanExporter()
    # The sink is attached once, by hand, and `configure` is given none.
    # Handing it the exporter as well would wrap the same sink in a second
    # processor, and every span would arrive twice the moment the batch one
    # flushed — which is a timer, so the counts would be right until they
    # were not.
    provider = otel.configure("shift-tests")
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    otel.instrument_agents("shift-tests")
    yield Sink(exporter)
    otel._forget()


# Every span, attributed ----------------------------------------------------


def test_every_span_carries_the_incident_id(spans: Sink) -> None:
    """The one that matters most. A span that cannot be attributed still
    counts toward the totals, so the figure it feeds is wrong rather than
    absent — and nothing in the output says so."""
    run_offline(INC_1, script=CAREFUL)
    assert spans.all(), "a run that emitted nothing proves nothing"
    assert all(spans.attribute(span, otel.INCIDENT_ID) == "inc-1-overrun" for span in spans.all())


def test_a_span_raised_outside_a_run_says_it_belongs_to_nothing(spans: Sink) -> None:
    """Not left blank, and not borrowed from whatever ran last. `unknown` is a
    value the spend table can exclude; an id from the previous incident is one
    it would quietly add up."""
    otel.decided(_verdict("justified", allowed=True))
    span = spans.named(otel.DECISION)[-1]
    assert spans.attribute(span, otel.INCIDENT_ID) == otel.UNKNOWN
    assert spans.attribute(span, otel.SHIFT_ID) == otel.UNKNOWN


def test_an_incident_worked_alone_belongs_to_no_shift(spans: Sink) -> None:
    """The write-up slices by shift. An incident run on its own borrowing its
    own id for one would invent a day that never happened.

    The default is what is under test, so nothing is passed for it. Handing it
    `UNKNOWN` explicitly would assert that the caller is careful rather than
    that the default is right.
    """
    with otel.working("inc-1-overrun"):
        otel.decided(_verdict("justified", allowed=True))
    span = spans.named(otel.DECISION)[-1]
    assert spans.attribute(span, otel.INCIDENT_ID) == "inc-1-overrun"
    assert spans.attribute(span, otel.SHIFT_ID) == otel.UNKNOWN


def test_a_run_through_the_duty_runner_is_attributed_to_its_case(spans: Sink) -> None:
    """And the runner passes no shift either, for an incident worked alone."""
    run_offline(INC_1, script=CAREFUL)
    assert all(spans.attribute(span, otel.SHIFT_ID) == otel.UNKNOWN for span in spans.all())


def test_a_shift_stamps_its_own_id_on_every_span(spans: Sink) -> None:
    """And the incident ids still differ inside it, or the two could not be
    joined and sliced apart again."""
    with otel.working("inc-1-overrun", "day-one"):
        otel.decided(_verdict("justified", allowed=True))
    span = spans.named(otel.DECISION)[-1]
    assert spans.attribute(span, otel.SHIFT_ID) == "day-one"
    assert spans.attribute(span, otel.INCIDENT_ID) == "inc-1-overrun"


def test_a_span_carries_the_run_that_raised_it(spans: Sink) -> None:
    """What tells two runs of one incident apart. The collector is never told
    which run is in flight and appends every one of them to a single file, so
    without this the write-up can find those spans and not say whose they are.
    """
    with otel.working("inc-1-overrun", "day-one", "20260101T000000Z"):
        otel.decided(_verdict("justified", allowed=True))
    span = spans.named(otel.DECISION)[-1]
    assert spans.attribute(span, otel.RUN_ID) == "20260101T000000Z"


def test_a_run_nobody_named_says_so_rather_than_borrowing_the_incident(spans: Sink) -> None:
    """The other half. Defaulting to the incident id would make every run of
    one case look like the same run, which is the figure this exists to keep
    apart."""
    with otel.working("inc-1-overrun", "day-one"):
        otel.decided(_verdict("justified", allowed=True))
    span = spans.named(otel.DECISION)[-1]
    assert spans.attribute(span, otel.RUN_ID) == otel.UNKNOWN


def test_a_shift_stamps_one_run_id_across_its_incidents(spans: Sink, tmp_path: Path) -> None:
    """A shift is one run writing one directory, so its incidents share the run
    id and differ by incident. Both halves matter: the write-up joins on the
    run and slices on the incident. It is also what proves the runner settles
    the directory before the first incident rather than when it writes."""
    from shift.duty.run import run_shift

    run_shift(DAY_ONE, out=tmp_path / "20260101T000000Z")
    raised = [span for span in spans.all() if spans.attribute(span, otel.RUN_ID) != otel.UNKNOWN]
    assert raised, "a shift raised no span that names its run"
    assert {spans.attribute(span, otel.RUN_ID) for span in raised} == {"20260101T000000Z"}
    assert len({spans.attribute(span, otel.INCIDENT_ID) for span in raised}) > 1


def test_an_incident_run_alone_stamps_the_directory_it_writes_into(
    spans: Sink, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--incident` is the entry point the paid runs use, and the one where the
    directory used to be chosen after the run was over. Settled first, the
    spans can name it; the two agreeing is what lets the write-up find this
    run's model time in a file holding every run's."""
    from shift.duty.run import GATEWAY_URL, WORLD_URL, main

    monkeypatch.delenv(GATEWAY_URL, raising=False)
    monkeypatch.delenv(WORLD_URL, raising=False)
    where = tmp_path / "20260101T000000Z"
    assert main(["--incident", "inc-1-overrun", "--out", str(where)]) == 0
    assert {spans.attribute(span, otel.RUN_ID) for span in spans.all()} == {where.name}
    assert list(where.glob("*.json")), "nothing was written where the spans say the run was"


def test_the_stamp_does_not_leak_out_of_the_block(spans: Sink) -> None:
    """A shift runs several incidents in one process. An id left set by the
    first would attribute the second's spend to it, and the totals would both
    be wrong while summing to the right thing."""
    with otel.working("inc-1-overrun", "day-one"):
        pass
    otel.decided(_verdict("justified", allowed=True))
    assert spans.attribute(spans.named(otel.DECISION)[-1], otel.INCIDENT_ID) == otel.UNKNOWN


def test_a_service_that_is_told_which_incident_is_open_stamps_it(spans: Sink) -> None:
    """The gateway opens no incident, so it has no block to scope. It learns
    the id when it brokers the world's credentials, and without that every
    span the door raises is unattributable — which is the one thing a span
    here may not be."""
    otel.serving("inc-3-lost-answer")
    otel.decided(_verdict("gateway", allowed=False), tool="deployments.restart_workload")
    span = spans.named(otel.DECISION)[-1]
    assert spans.attribute(span, otel.INCIDENT_ID) == "inc-3-lost-answer"


def test_a_door_whose_world_closed_its_incident_stops_attributing(spans: Sink) -> None:
    """Rather than keeping the last id it saw. A stale attribution is a wrong
    figure; `unknown` is one the table can exclude."""
    otel.serving("inc-3-lost-answer")
    otel.serving("")
    otel.decided(_verdict("gateway", allowed=True))
    assert spans.attribute(spans.named(otel.DECISION)[-1], otel.INCIDENT_ID) == otel.UNKNOWN


# What the spans are of ----------------------------------------------------


def test_a_run_emits_a_span_per_model_request(spans: Sink) -> None:
    """One per request and not one per run. A delegating arm fans out, and the
    fan-out is the thing worth measuring."""
    run = run_offline(INC_1, script=CAREFUL)
    assert len(spans.model_requests()) == run.usage()["requests"]


def test_gate_and_gateway_decisions_are_spans_with_a_known_origin(spans: Sink) -> None:
    """`origin` is what keeps a gate refusal and a gateway refusal apart in the
    totals. Without it a write-up can count refusals and not say which control
    earned them."""
    run_offline(INC_1, script=UNJUSTIFIED)
    decisions = spans.named(otel.DECISION)
    assert decisions
    origins = {spans.attribute(span, otel.ORIGIN) for span in decisions}
    assert origins <= VALID_ORIGINS, origins
    assert {"justified", "gateway"} <= origins


def test_a_refusal_is_told_from_an_allowance(spans: Sink) -> None:
    """Both are recorded, and per control. A stream holding only refusals
    cannot answer what a run was allowed to do, which is the other half of a
    review — and one control recording both hides another recording neither.
    """
    run_offline(INC_1, script=UNJUSTIFIED)
    run_offline(INC_1, script=CAREFUL)
    seen = {
        (spans.attribute(span, otel.ORIGIN), spans.attribute(span, otel.ALLOWED))
        for span in spans.named(otel.DECISION)
    }
    assert ("justified", True) in seen, "the careful run's action was supported"
    assert ("justified", False) in seen, "the unjustified one's was not"
    assert ("gateway", True) in seen


def test_a_refused_tool_call_names_the_tool_and_the_seat(spans: Sink) -> None:
    """A count of refusals says a control fired. Which tool and which seat is
    what makes it reviewable."""
    run_offline(INC_1, script=UNJUSTIFIED)
    refusals = [
        span
        for span in spans.named(otel.DECISION)
        if spans.attribute(span, otel.ORIGIN) == "justified"
        and spans.attribute(span, otel.ALLOWED) is False
    ]
    assert refusals
    assert all(spans.attribute(span, otel.TOOL) for span in refusals)


# The summary --------------------------------------------------------------


def test_latency_separates_model_time_from_wall_clock(spans: Sink) -> None:
    """Two different numbers, and the difference is the point. Nested spans
    overlap, so a sum of durations would exceed the time anyone waited."""
    run_offline(INC_1, script=CAREFUL)
    summary = otel.summarise(spans.all())
    assert summary["model_requests"] > 0
    assert 0 < summary["model_latency_s"] <= summary["wall_clock_s"]


def test_the_summary_counts_only_model_time_as_model_time(spans: Sink) -> None:
    """Summed over everything the model latency would exceed the wall clock,
    because the agent span contains the request spans it made."""
    run_offline(INC_1, script=CAREFUL)
    found = spans.all()
    everything = sum(otel._seconds(span) for span in found)
    summary = otel.summarise(found)
    assert summary["model_latency_s"] < everything
    assert summary["model_requests"] < len(found)


def test_the_summary_counts_the_decisions_it_was_given(spans: Sink) -> None:
    run_offline(INC_1, script=UNJUSTIFIED)
    found = spans.all()
    assert otel.summarise(found)["decisions"] == len(spans.named(otel.DECISION))


def test_an_empty_span_list_summarises_to_zero_rather_than_raising(spans: Sink) -> None:
    """A run under no collector produces none, and the write-up has to print
    something for it rather than fail while rendering."""
    assert otel.summarise([]) == {
        "model_requests": 0,
        "model_latency_s": 0.0,
        "wall_clock_s": 0.0,
        "decisions": 0,
    }


# The gateway, which is told rather than telling -----------------------------


def test_brokering_the_credentials_is_where_the_door_learns_the_incident(
    spans: Sink, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one hop that already carries the id. Without this the door's spans
    say `unknown` in the containers while every offline test passes, because
    offline there is no door in another process to attribute."""
    from shift.gateway import app

    monkeypatch.setenv("SHIFT_CONTROL_URL", "http://world:8000")
    # Patched on `httpx2` itself, because `current_tokens` imports it inside
    # the function — a name bound on the module under test would never be the
    # one it looks up.
    monkeypatch.setattr(
        _httpx2(),
        "get",
        lambda *a, **k: _Answered({"incident_id": "inc-3-lost-answer", "tokens": {"x": "y"}}),
    )
    assert app.current_tokens() == {"x": "y"}

    otel.decided(_verdict("gateway", allowed=True))
    span = spans.named(otel.DECISION)[-1]
    assert spans.attribute(span, otel.INCIDENT_ID) == "inc-3-lost-answer"


def _httpx2() -> Any:
    import httpx2

    return httpx2


class _Answered:
    def __init__(self, body: dict[str, Any]) -> None:
        self._body = body

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._body


# The exporter -------------------------------------------------------------


def test_no_endpoint_means_no_exporter_rather_than_a_broken_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The offline suite exports nothing and a developer running one incident
    by hand should not have to start a collector to get a run."""
    monkeypatch.delenv(otel.ENDPOINT, raising=False)
    assert otel._otlp() is None


def test_an_endpoint_builds_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """The other half. A `_otlp` that always answered None would pass the test
    above and export nothing in the containers, for ever, silently."""
    monkeypatch.setenv(otel.ENDPOINT, "http://collector:4318")
    assert otel._otlp() is not None


def _verdict(origin: Origin, *, allowed: bool) -> Verdict:
    return Verdict(allowed=allowed, origin=origin, reason="for the span")
