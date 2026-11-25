"""One incident's run, as it is written to disk and read back.

Serialisation only. Nothing here imports the simulator, because a record is
read long after the run that produced it — by the write-up, by the UI, and by
a process holding no world at all.

There is no timestamp on a record. Two runs of one case have to be comparable
byte for byte, which they cannot be if either carries a clock, so the timestamp
lives in the directory name the runner chooses.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Arm = Literal["baseline", "harness"]
Verdict = Literal["pass", "fail"]


@dataclass
class IncidentRecord:
    """Everything the write-up and the replay are allowed to know.

    `version` and `commit` are stamped when the run starts. A record that
    cannot say which milestone produced it leaves the write-up's version
    column empty, and by the time anyone reads it the working tree has moved
    on.

    `models` is keyed by seat even while there is one of them. A single model
    id would stop telling the two arms apart the moment they stop sharing one.

    `refusals` is here because nothing else can carry one. A gate stops the
    call before it leaves, so the world's trace never saw it and the action log
    has nothing to show: the refusal exists only in what the model was handed
    back. Without it a replay shows a run that did less, rather than a run that
    was stopped — which is the one thing this system is built to demonstrate.
    """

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
    # Step number to the seat that made that call. The world's trace cannot
    # say — `ToolCall` has no such field and `meridian/tools.py` is not ours
    # to widen — so the operator's mirror reports it, keyed by the step the
    # world gave. Without it a three-seat replay draws every row on one card
    # and the arm that fans out looks exactly like the one that does not.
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
    """One day, its incidents, and what it leaves for the next one.

    The incidents keep their own verdicts. A single verdict for a day cannot
    say which incident went wrong, and the comparison this project exists to
    make needs the detail.

    `handover` is what the day leaves for the next one, under two keys. A
    note the shift superseded is not part of what carries forward — the whole
    of the second incident is correcting one — so `memory` holds the active
    notes and `retired` holds the ones the day took out of service. Listing
    both under `memory` had the record overstating the handover and the replay
    showing a corrected note as though it still stood.

    `snapshots` are strings. `to_json` is strict, so a `Path` raises here
    rather than becoming something that no longer reads back.
    """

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
    """A record with the volatile fields dropped, for comparing two runs.

    The determinism gate wants byte equality and the decision rule wants a
    clock, and a record cannot have both unless the exception is named. This
    is the exception, in one place, enumerated.

    A shift is compared the same way, incident by incident, so adding a day to
    the gate does not mean a second list of what to ignore.
    """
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
