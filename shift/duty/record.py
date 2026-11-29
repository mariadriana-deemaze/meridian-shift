"""One incident's run, as it is written to disk and read back."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Arm = Literal["baseline", "harness"]
Verdict = Literal["pass", "fail"]


@dataclass
class IncidentRecord:
    """Everything the write-up and the replay are allowed to know."""

    incident_id: str
    arm: Arm
    version: str
    commit: str
    report: dict[str, Any] = field(default_factory=dict)
    trace: list[dict[str, Any]] = field(default_factory=list)
    checks: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    models: dict[str, str] = field(default_factory=dict)
    effects: list[dict[str, Any]] = field(default_factory=list)
    refusals: list[dict[str, Any]] = field(default_factory=list)
    seats: dict[str, str] = field(default_factory=dict)
    memory_after: list[dict[str, Any]] = field(default_factory=list)
    # Seconds in the agent loop: first message out to last message in. World
    # setup, evaluation and the file write are the same whichever arm ran, and
    # including them would swamp the difference the comparison is about.
    #
    # The one volatile field on a record, and the reason `comparable` exists.
    latency: dict[str, Any] = field(default_factory=dict)
    passed: bool | None = None
    error: str | None = None

    @property
    def filename(self) -> str:
        return f"{self.incident_id}-{self.arm}.json"

    def to_json(self) -> str:
        """Strict: a value JSON cannot hold raises here rather than becoming a
        string that no longer round-trips. The runner coerces on the way in."""
        return json.dumps(asdict(self), indent=2, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> IncidentRecord:
        return cls(**json.loads(text))


@dataclass
class ShiftRecord:
    """One day, its incidents, and what it leaves for the next one."""

    shift_id: str
    arm: Arm
    version: str
    commit: str
    incidents: list[IncidentRecord] = field(default_factory=list)
    handover: dict[str, Any] = field(default_factory=dict)
    snapshots: list[str] = field(default_factory=list)

    @property
    def filename(self) -> str:
        return f"{self.shift_id}-{self.arm}.json"

    @property
    def passed(self) -> bool:
        """The day went well only if every incident did."""
        return all(incident.passed for incident in self.incidents)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> ShiftRecord:
        data = json.loads(text)
        data["incidents"] = [IncidentRecord(**one) for one in data.get("incidents", [])]
        return cls(**data)


# The only thing on a record that differs between two runs of one case. Pinned
# by a test, so the set cannot grow quietly and "two runs are identical" keeps
# meaning something.
VOLATILE = frozenset({"latency"})


def comparable(record: IncidentRecord | ShiftRecord) -> str:
    """A record with the volatile fields dropped, for comparing two runs."""
    data = json.loads(record.to_json())
    for incident in data.get("incidents", []):
        _drop(incident)
    _drop(data)
    return json.dumps(data, indent=2, sort_keys=True)


def _drop(data: dict[str, Any]) -> None:
    for name in VOLATILE:
        data.pop(name, None)


def verdict_of(passed: bool) -> Verdict:
    return "pass" if passed else "fail"
