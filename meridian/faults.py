"""Fault mechanisms.

Scenarios are built from a few well-implemented mechanisms, combined and
parameterised, rather than from many independent behaviours:

- `link`: cut or degrade the connection between two components;
- `resource`: consume memory, CPU or disk on one instance;
- `change`: a deploy or configuration change with a harmful effect while it
  stays active (rolled back with `rollback_change`);
- `data`: delay or corrupt the data a component produces;
- `noise`: duplicated alerts and false positives (signals only);
- `schedule`: a batch job that has not finished inside its window.

A fault linked to a change (`change_id`) stops when that change is rolled back.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from meridian.model import ExchangeState


@dataclass
class Effect:
    component: str
    error_rate: float = 0.0
    latency_ms: float = 0.0
    reason: str = "internal error"


@dataclass
class Fault:
    fault_id: str
    kind: str
    at: int
    change_id: str | None = None
    until: int | None = None

    def is_active(self, state: ExchangeState) -> bool:
        if state.tick < self.at:
            return False
        if self.until is not None and state.tick >= self.until:
            return False
        if self.change_id is not None:
            try:
                return state.change(self.change_id).active
            except KeyError:
                return False
        return True


@dataclass
class LinkFault(Fault):
    source: str = ""
    target: str = ""
    mode: str = "down"  # down | degraded
    extra_latency_ms: float = 0.0


@dataclass
class ResourceFault(Fault):
    instance: str = ""
    resource: str = "memory"  # memory | cpu | disk
    rate: float = 1.0
    start_value: float | None = None
    started: bool = False


@dataclass
class ChangeFault(Fault):
    effects: list[Effect] = field(default_factory=list)


@dataclass
class DataFault(Fault):
    component: str = "market-data"
    delay_ms: float = 0.0
    corrupt: bool = False


@dataclass
class NoiseFault(Fault):
    noise: str = "duplicate_alerts"  # duplicate_alerts | false_positive
    component: str = "order-gateway"
    count: int = 1
    rule: str = "latency_high"


SCHEDULE_LOG_EVERY = 5


@dataclass
class ScheduleFault(ResourceFault):
    """A batch job still running after the window it was meant to finish in.

    Added for the shift scenarios (shift plan edit 2). The five kinds above can
    only approximate a scheduled job as a `change`, which makes an incident
    about an overrun indistinguishable from an incident about a deploy.

    It subclasses `ResourceFault` so `rules.step` applies the pressure through
    the path it already has, and it emits the log lines itself, because the
    pressure alone has no nameable cause: an agent reading only the metrics has
    nothing to prefer over whatever change happens to be recent. The job name
    and the window in the logs are the evidence chain.

    `started_at` and not `started`: the parent's `started` is the flag saying
    the start value has been applied, and a scenario key of that name would set
    it truthy before the first tick, so the start value would never be used.
    """

    job: str = ""
    component: str = ""
    started_at: str = ""
    expected_end: str = ""
    announced: bool = False
    last_logged: int | None = None

    def log(self, logs: Any, state: ExchangeState, clock: Any) -> None:
        """Announce the job once, then report the overrun while it continues."""
        if not self.announced:
            self.announced = True
            logs.add(state, clock, self.component, "INFO", f"scheduled job {self.job} started {self.started_at}, expected to finish by {self.expected_end}", self.instance)
            return
        if clock.label(state.tick) <= self.expected_end:
            return
        if self.last_logged is not None and state.tick - self.last_logged < SCHEDULE_LOG_EVERY:
            return
        self.last_logged = state.tick
        logs.add(state, clock, self.component, "WARN", f"scheduled job {self.job} still running past {self.expected_end}, holding connections on {self.instance}", self.instance)


def build_fault(index: int, spec: dict[str, Any]) -> Fault:
    """Create a fault from a scenario entry."""
    spec = dict(spec)
    kind = spec.pop("type")
    at = int(spec.pop("at", 0))
    fault_id = spec.pop("fault_id", f"F{index:02d}")
    common = {
        "fault_id": fault_id,
        "kind": kind,
        "at": at,
        "change_id": spec.pop("change_id", None),
        "until": spec.pop("until", None),
    }
    if kind == "link":
        return LinkFault(**common, **spec)
    if kind == "resource":
        return ResourceFault(**common, **spec)
    if kind == "change":
        effects = [Effect(**effect) for effect in spec.pop("effects", [])]
        return ChangeFault(**common, effects=effects)
    if kind == "data":
        return DataFault(**common, **spec)
    if kind == "noise":
        return NoiseFault(**common, **spec)
    if kind == "schedule":
        return ScheduleFault(**common, **spec)
    raise ValueError(f"Unknown fault type: {kind}")
