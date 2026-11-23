"""A shift, and the incidents it opens.

World-side, so touching the simulator is what this module is for. One process,
no HTTP and no MCP: those wrap this, not the other way round.

Two nested scopes. The **shift** holds the memory store and the identity on
duty; the **incident** holds component state, clock, fault schedule, action log
and trace. Each incident gets a fresh world, and memory is the only thing that
crosses one.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from meridian.agent_runtime import identity_for, open_memory
from meridian.memory import MemoryStore
from meridian.scenarios import load_scenario
from meridian.simulator import Simulator
from meridian.tools import MeridianTools

DEFAULT_ROLE = "on-call"


@dataclass
class Incident:
    """One open incident: the case it came from, and the world it runs in."""

    id: str
    sim: Simulator
    tools: MeridianTools
    case_path: Path
    checks_path: Path | None
    # Who the run acts as. Kept rather than discarded after naming the actor:
    # the facts an action is judged against carry the role, and an operator
    # with no world asks the world for them.
    identity: dict[str, Any]
    memory: MemoryStore


class Shift:
    """One day's incidents in order, over one memory store.

    The store is a file, so a snapshot is a file copy and a restore is a copy
    back. That is the whole mechanism, and it is what lets one incident of a
    shift be re-run alone: put the memory back as it stood when that incident
    opened, and the run has the same inputs it had the first time.
    """

    def __init__(self, shift_path: str | Path, *, memory_path: str | Path | None = None) -> None:
        self.path = Path(shift_path)
        if not self.path.is_file():
            raise FileNotFoundError(f"No shift file at {self.path}")
        data = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}

        self.id = str(data.get("id", self.path.parent.name))
        self.title = str(data.get("title", ""))
        self.role = str(data.get("actor", {}).get("role", DEFAULT_ROLE))
        self.incidents: list[str] = [str(name) for name in data.get("incidents", [])]
        self.opened: list[Incident] = []

        # One store for the day, seeded by nothing: a shift starts with what
        # earlier shifts left, and the cases seed their own notes as they open.
        self.memory = open_memory([], memory_path)
        self._snapshots = self.memory.path.parent / "snapshots"

    def case_path(self, incident_id: str) -> Path:
        return self.path.parent / "cases" / f"{incident_id}.yaml"

    def open_next(self) -> Incident:
        """The next incident, in a world of its own.

        `StopIteration` and not `None` at the end. The runner loops on this,
        and a `None` would read as an incident that failed to open.
        """
        if len(self.opened) >= len(self.incidents):
            raise StopIteration(f"{self.id} has no incident after {len(self.opened)}")
        incident = open_incident(
            self.case_path(self.incidents[len(self.opened)]),
            role=self.role,
            memory=self.memory,
        )
        self.opened.append(incident)
        return incident

    def snapshot(self, after: int | None = None) -> Path:
        """The store as it stands, copied aside and named for how far we are.

        A copy and never a second name for the live file: an alias would
        restore whatever the shift ended with, and every replay would agree
        with itself while proving nothing.

        `after` says which incident has just finished. It defaults to how many
        this object has opened, which is right when the shift opened them —
        and wrong for the offline runner, which reads the order from here and
        works the incidents through `run_arm`. Left to default there, every
        snapshot would overwrite the last.
        """
        self._snapshots.mkdir(parents=True, exist_ok=True)
        position = len(self.opened) if after is None else after
        taken = self._snapshots / f"{self.id}-after-{position:02d}.db"
        shutil.copyfile(self.memory.path, taken)
        return taken

    def restore(self, snapshot: str | Path) -> None:
        """Put the memory back as that snapshot had it."""
        shutil.copyfile(Path(snapshot), self.memory.path)


def _seed(store: MemoryStore, records: list[dict[str, Any]], case_path: Path) -> None:
    """Apply a case's `memory_seed`, refusing any record without an id.

    `MemoryStore.add` inserts or ignores on `memory_id`, so a seeded record
    that has one can be applied any number of times. One that does not is
    numbered afresh each time, and a case is seeded more than once in two
    ordinary situations: an incident replayed from a snapshot, and the offline
    shift runner, which points `run_incident` at the same file the `Shift`
    already opened. Either way the day ends holding two of every note.

    Raised rather than fixed up here. Inventing an id would make the same case
    seed different records in different runs, which is worse than the
    duplicate and much harder to see.
    """
    missing = [record for record in records if not record.get("memory_id")]
    if missing:
        subjects = ", ".join(str(record.get("subject", "?")) for record in missing)
        raise ValueError(
            f"{case_path}: every memory_seed entry needs a memory_id; missing on {subjects}"
        )
    store.seed(records)


def open_incident(
    case_path: Path, *, role: str = DEFAULT_ROLE, memory: MemoryStore | None = None
) -> Incident:
    """Load a case, build the world for it, and resolve its checks file.

    `role` is an identity in `meridian/data/identities.yaml`, not a seat. Seats
    are ours and divide tool access; the role is who the run acts as.

    `memory` is the shift's store when there is a shift, and the case's
    `memory_seed` is applied to it either way. That seed is how a note exists
    at all: there is no tool that writes one, only `recall_memory` and
    `correct_memory`, so an incident that is meant to inherit something has to
    be handed it by the case that comes before it.

    Seeded records must carry a `memory_id`, which `_seed` insists on.
    """
    case_path = Path(case_path)
    if not case_path.is_file():
        raise FileNotFoundError(f"No case file at {case_path}")

    try:
        scenario = load_scenario(case_path)
    except yaml.YAMLError as error:
        raise ValueError(f"{case_path} is not valid YAML: {error}") from error
    except KeyError as error:
        # `load_scenario` does `data.pop("id")`, so a case with no `id:` raises
        # a bare KeyError naming only 'id'. The path is the useful half.
        raise ValueError(f"{case_path} has no {error} field") from error

    identity = identity_for(role)
    sim = Simulator(scenario)
    store = memory if memory is not None else open_memory([], None)
    _seed(store, scenario.memory_seed, case_path)

    # The simulator's own rule, from `agent_runtime.find_solution`: public
    # checks sit at `<case>/../../checks/<id>.yaml`, keyed on the scenario's
    # `id:` and never on the filename. `find_solution` itself is not used
    # because it falls back to `MERIDIAN_SOLUTIONS` and a trainer's private
    # solutions directory, which would silently score our run against someone
    # else's file.
    checks_path = case_path.parent.parent / "checks" / f"{scenario.scenario_id}.yaml"

    return Incident(
        id=scenario.scenario_id,
        sim=sim,
        tools=MeridianTools(sim, actor=identity["name"]),
        case_path=case_path,
        checks_path=checks_path if checks_path.is_file() else None,
        identity=identity,
        # A store of its own when it has no shift, so one incident is a shift
        # of one rather than a special case with no memory at all.
        memory=store,
    )
