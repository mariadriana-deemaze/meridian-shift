"""Spans, stamped with the run that produced them.

Observation and never control. Nothing here refuses anything; a gate that
depended on a span would be a gate that stops working when the collector is
down.

**Every span carries the shift and the incident**, and that is the whole reason
this module owns a `SpanProcessor` rather than a set of helpers. Most spans in a
run are not ours — pydantic-ai emits one per model request and one per agent
invocation — so attributes set at our own call sites would cover the minority
and miss exactly the spans the spend table is read from. Stamping on start
covers every span there is, including the ones somebody adds later.

A span with no incident id is worse than no span. It still counts toward the
totals and cannot be attributed to the run that caused it, so the figure is
wrong in a direction nobody notices.

The exporter is chosen by the environment. With no `OTEL_EXPORTER_OTLP_ENDPOINT`
there is nowhere to send anything, so the provider records and drops — which is
what the offline suite wants, and what a developer running one incident by hand
gets without having to think about it.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from opentelemetry.context.context import Context
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

SHIFT_ID = "shift.id"
INCIDENT_ID = "incident.id"
RUN_ID = "run.id"
ORIGIN = "origin"
ALLOWED = "allowed"
TOOL = "tool"

ENDPOINT = "OTEL_EXPORTER_OTLP_ENDPOINT"
SERVICE_NAME = "OTEL_SERVICE_NAME"

DECISION = "decision"
MODEL_REQUEST = "chat"
OPERATION = "gen_ai.operation.name"

UNKNOWN = "unknown"

# What run the current task is working. A ContextVar and not a module global:
# a shift runs several incidents in one process, and an id left set by the
# first would attribute the second's spend to it.
_WORKING: ContextVar[tuple[str, str, str]] = ContextVar(
    "working", default=(UNKNOWN, UNKNOWN, UNKNOWN)
)

# What incident this whole process is serving, for a service that is told
# rather than one that works a day. A module global and deliberately not a
# ContextVar: the gateway learns the id while building a client in one task and
# raises its spans while handling a request in another, and a ContextVar set in
# the first is simply absent in the second. That is how the door's spans came
# out `unknown` in the containers while every offline test passed.
_SERVING = UNKNOWN

_PROVIDER: TracerProvider | None = None


class Stamped(SpanProcessor):
    """Put the shift and the incident on every span as it starts.

    On start rather than on end, because an exporter may read a span before it
    finishes and because a span that was never stamped cannot be repaired
    afterwards.
    """

    def on_start(self, span: Span, parent_context: Context | None = None) -> None:
        shift_id, incident_id, run_id = _WORKING.get()
        # The block wins when there is one. A process that works several runs
        # scopes each; a process that was told which single run is open has no
        # block to scope, and falls back to what it was told.
        span.set_attribute(SHIFT_ID, shift_id)
        span.set_attribute(INCIDENT_ID, incident_id if incident_id != UNKNOWN else _SERVING)
        span.set_attribute(RUN_ID, run_id)

    def on_end(self, span: ReadableSpan) -> None:
        return None

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return True


def serving(incident_id: str) -> None:
    """Attribute every later span in this process to one incident.

    For a service that is told which incident is open rather than opening one.
    The gateway learns it when it brokers the world's credentials, and the
    world serves one incident at a time on fixed ports — so there is one right
    answer per process and no block to scope it to.

    Unset rather than remembered when the id is empty: a gateway whose world
    has closed its incident should stop attributing, not keep stamping the
    last one it saw.
    """
    global _SERVING
    _SERVING = incident_id or UNKNOWN


@contextmanager
def working(incident_id: str, shift_id: str = UNKNOWN, run_id: str = UNKNOWN) -> Iterator[None]:
    """Attribute every span raised inside this block to one run.

    `shift_id` defaults to unknown rather than to the incident, because an
    incident run on its own is not a shift of one for reporting purposes — the
    write-up slices by shift and a borrowed id would invent a day.

    `run_id` is the directory the record will be written to, which is the only
    thing that tells two runs of one incident apart. The collector is a
    long-running service and cannot know which run is in flight, so it appends
    every span to one file; without this the write-up can find those spans and
    not say which run they belong to, and summing them would charge one run
    with every earlier run's model time.
    """
    token = _WORKING.set((shift_id, incident_id, run_id))
    try:
        yield
    finally:
        _WORKING.reset(token)


def configure(service: str | None = None, exporter: Any = None) -> TracerProvider:
    """One provider for this process, with the stamp and whatever sink there is.

    Idempotent. Three services import this and the duty runner calls it again
    per run; building a second provider would leave the first one's spans going
    nowhere, which looks like a service that stopped reporting.
    """
    global _PROVIDER
    if _PROVIDER is not None:
        if exporter is not None:
            _PROVIDER.add_span_processor(BatchSpanProcessor(exporter))
        return _PROVIDER

    provider = TracerProvider(resource=_resource(service))
    provider.add_span_processor(Stamped())
    sink = exporter if exporter is not None else _otlp()
    if sink is not None:
        provider.add_span_processor(BatchSpanProcessor(sink))
    _PROVIDER = provider
    return provider


def instrument_agents(service: str | None = None, exporter: Any = None) -> None:
    """Point every agent in this process at our provider.

    `instrument_all` and not a per-agent setting: the seats build their own
    agents inside the Lead's tools, so an arm would otherwise report the top
    level and lose the fan-out — which is the part worth measuring.
    """
    from pydantic_ai import Agent, InstrumentationSettings

    Agent.instrument_all(InstrumentationSettings(tracer_provider=configure(service, exporter)))


def decided(verdict: Any, tool: str = "") -> None:
    """Record one control's decision as a span of its own.

    The spans say which control decided and what it decided, never why it was
    right. `origin` is what keeps a gate refusal and a gateway refusal apart
    in the totals; without it the write-up can count refusals and not say
    which control earned them.
    """
    span = _tracer().start_span(DECISION)
    span.set_attribute(ORIGIN, str(getattr(verdict, "origin", UNKNOWN)))
    span.set_attribute(ALLOWED, bool(getattr(verdict, "allowed", False)))
    if tool:
        span.set_attribute(TOOL, tool)
    span.end()


def decided_at_the_door(error: str, tool: str, seat: str) -> None:
    """The gateway's verdict, which is not a `Verdict`.

    Every call and not only the refused ones: a stream holding refusals alone
    cannot answer what a run was *allowed* to do, which is the other half of a
    review. An empty `error` is an allowance.

    Its own entry point because the door's verdict is a dict — what it hands
    back goes to the model — so `decided` would read no origin off it. It also
    carries two things a gate has not got: the seat, and what it refused
    *for*. A gate says it refused; the door says `idempotency_key_required`.
    """
    span = _tracer().start_span(DECISION)
    span.set_attribute(ORIGIN, "gateway")
    span.set_attribute(ALLOWED, not error)
    span.set_attribute(TOOL, tool)
    span.set_attribute("seat", seat)
    if error:
        span.set_attribute("error", error)
    span.end()


def summarise(spans: Sequence[ReadableSpan]) -> dict[str, Any]:
    """Model time and wall clock, from the spans alone.

    Two different numbers and the difference is the point: a run that spends
    twelve seconds in one model request is not the same as one that spends
    twelve seconds across four, and neither is the same as the wall clock a
    person waited. The orchestrated arm fans out, so its wall clock can be
    shorter than the time its seats spent between them.
    """
    model = [span for span in spans if (span.attributes or {}).get(OPERATION) == MODEL_REQUEST]
    return {
        "model_requests": len(model),
        "model_latency_s": round(sum(_seconds(span) for span in model), 6),
        "wall_clock_s": round(_elapsed(spans), 6),
        "decisions": len([span for span in spans if span.name == DECISION]),
    }


def _tracer() -> Any:
    return configure().get_tracer("shift")


def _seconds(span: ReadableSpan) -> float:
    if span.start_time is None or span.end_time is None:
        return 0.0
    return (span.end_time - span.start_time) / 1_000_000_000


def _elapsed(spans: Sequence[ReadableSpan]) -> float:
    """First start to last end, over everything. Nested spans overlap, so a sum
    of durations would exceed the time anyone waited."""
    starts = [span.start_time for span in spans if span.start_time is not None]
    ends = [span.end_time for span in spans if span.end_time is not None]
    if not starts or not ends:
        return 0.0
    return (max(ends) - min(starts)) / 1_000_000_000


def _resource(service: str | None) -> Any:
    from opentelemetry.sdk.resources import SERVICE_NAME as RESOURCE_SERVICE
    from opentelemetry.sdk.resources import Resource

    return Resource.create({RESOURCE_SERVICE: service or os.getenv(SERVICE_NAME, "shift")})


def _otlp() -> Any:
    """The collector, if the environment names one.

    Absent, the provider records and drops. That is deliberate: the offline
    suite exports nothing, and a developer running one incident by hand does
    not have to start a collector to get a run.
    """
    if not os.getenv(ENDPOINT):
        return None
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    return OTLPSpanExporter()


def _forget() -> None:
    """Drop the process-wide provider and whatever it was serving. For tests."""
    global _PROVIDER, _SERVING
    _PROVIDER = None
    _SERVING = UNKNOWN
