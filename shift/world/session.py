"""Opening one incident from a case file.

World-side, so touching the simulator is what this module is for. One process,
no HTTP and no MCP: those wrap this, not the other way round.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from meridian.agent_runtime import identity_for, open_memory
from meridian.memory import MemoryStore
from meridian.scenarios import load_scenario
from meridian.simulator import Simulator
from meridian.tools import MeridianTools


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


def open_incident(case_path: Path, *, role: str = "on-call") -> Incident:
    """Load a case, build the world for it, and resolve its checks file.

    `role` is an identity in `meridian/data/identities.yaml`, not a seat. Seats
    are ours and divide tool access; the role is who the run acts as, and every
    incident runs as `on-call`.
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
        memory=open_memory(scenario.memory_seed, None),
    )
