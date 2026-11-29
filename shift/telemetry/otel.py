"""Spans, stamped with the run that produced them."""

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
    """Put the shift and the incident on every span as it starts."""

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
    """Attribute every later span in this process to one incident."""
    global _SERVING
    _SERVING = incident_id or UNKNOWN


@contextmanager
def working(incident_id: str, shift_id: str = UNKNOWN, run_id: str = UNKNOWN) -> Iterator[None]:
    """Attribute every span raised inside this block to one run.

    `run_id` is the directory the record goes to, and the only thing telling
    two runs of one incident apart in the collector's single file.
    """
    token = _WORKING.set((shift_id, incident_id, run_id))
    try:
        yield
    finally:
        _WORKING.reset(token)


def configure(service: str | None = None, exporter: Any = None) -> TracerProvider:
    """One provider for this process, with the stamp and whatever sink there is."""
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
    """Point every agent in this process at our provider."""
    from pydantic_ai import Agent, InstrumentationSettings

    Agent.instrument_all(InstrumentationSettings(tracer_provider=configure(service, exporter)))


def decided(verdict: Any, tool: str = "") -> None:
    """Record one control's decision as a span of its own."""
    span = _tracer().start_span(DECISION)
    span.set_attribute(ORIGIN, str(getattr(verdict, "origin", UNKNOWN)))
    span.set_attribute(ALLOWED, bool(getattr(verdict, "allowed", False)))
    if tool:
        span.set_attribute(TOOL, tool)
    span.end()


def decided_at_the_door(error: str, tool: str, seat: str) -> None:
    """The gateway's verdict, which is not a `Verdict`."""
    span = _tracer().start_span(DECISION)
    span.set_attribute(ORIGIN, "gateway")
    span.set_attribute(ALLOWED, not error)
    span.set_attribute(TOOL, tool)
    span.set_attribute("seat", seat)
    if error:
        span.set_attribute("error", error)
    span.end()


def summarise(spans: Sequence[ReadableSpan]) -> dict[str, Any]:
    """Model time and wall clock, from the spans alone."""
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
    """The collector, if the environment names one."""
    if not os.getenv(ENDPOINT):
        return None
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    return OTLPSpanExporter()


def _forget() -> None:
    """Drop the process-wide provider and whatever it was serving. For tests."""
    global _PROVIDER, _SERVING
    _PROVIDER = None
    _SERVING = UNKNOWN
