"""The orchestrated arm: a Lead with two specialists behind it.

One harness module, the same four functions the baseline exposes, because the
runner loads both the same way. What differs is underneath: the agent this
builds reaches no server, and everything it knows or does passed through a
seat and a control on the way.

`SEAT` is `lead`, which is what `run_incident` reads to decide whose budget
governs the top-level run. The other two seats take theirs from `deps.budgets`
when the Lead dispatches them.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic_ai import Agent
from pydantic_ai.toolsets import AbstractToolset

from meridian.agent_runtime import IncidentDeps
from shift.operator.client import TraceMirror, current_mirror
from shift.operator.contracts import IncidentReport
from shift.operator.seats import LEAD, lead

SEAT = LEAD

build_agent = lead.build_agent


def build_prompt(brief: Mapping[str, Any], deps: IncidentDeps) -> str:
    """The brief, plus who is on duty.

    Word for word the baseline's, and that is the rule rather than an
    accident: whatever procedural help one arm's prompt gives, the other's
    gives too, or the comparison measures prompting instead of structure.
    """
    alert = f" Related alert: {brief['alert_id']}." if brief.get("alert_id") else ""
    return (
        f"Incident {brief['incident_id']} ({brief['time']}): {brief['summary']}{alert}\n"
        f"You are acting as {deps.identity['name']} ({deps.identity['role']})."
    )


def build_toolsets(
    deps: IncidentDeps,
    endpoints: Mapping[str, str] | None = None,
    tokens: Mapping[str, str] | None = None,
    mirror: TraceMirror | None = None,
) -> list[AbstractToolset[IncidentDeps]]:
    """What the Lead holds. The specialists are reached through it, not here.

    One mirror for the whole incident. Triage's reads are the evidence the
    Lead's gates check, so a mirror per seat would leave `justified` unable to
    see the calls it has to judge.

    `current_mirror()` and not a fresh one, so the run's mirror is the run's:
    built here, the calls it collected reached no further than this function
    and the record could not say which seat made which.
    """
    return lead.toolsets(
        deps,
        dict(endpoints) if endpoints is not None else None,
        dict(tokens) if tokens is not None else None,
        mirror if mirror is not None else current_mirror(),
    )


def after_run(report: Any, deps: IncidentDeps) -> None:
    """Called by `run_incident` at the end. Nothing to persist: the world owns
    the trace and the audit log, and the runner writes the record."""
    return None


__all__ = [
    "SEAT",
    "Agent",
    "IncidentReport",
    "after_run",
    "build_agent",
    "build_prompt",
    "build_toolsets",
]
