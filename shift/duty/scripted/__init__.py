"""Deterministic models for the offline suite. Never written to satisfy a check.

The offline path lives here too, because it is the same thing from the other
end: a run with a scripted model in place of a paid one, every server built in
this process from the incident's own tools. No key, no socket, no money — which
is what lets the whole shift run in CI on every push.

What it drops is transport, never enforcement. The agent reaches the same
servers through the same toolsets and the same gates; only the hop is gone.
"""

from __future__ import annotations

from importlib import import_module
from pathlib import Path
from typing import Any

from meridian.agent_runtime import IncidentRun, run_incident
from shift.duty.scripted.models import (
    CAREFUL,
    RESTARTS_THE_SERVICE,
    RESTARTS_TWICE,
    ROLLS_BACK_THE_HERRING,
    ROLLS_BACK_UNREAD,
    SHORTCUT,
    UNJUSTIFIED,
)

__all__ = [
    "CAREFUL",
    "RESTARTS_THE_SERVICE",
    "RESTARTS_TWICE",
    "ROLLS_BACK_THE_HERRING",
    "ROLLS_BACK_UNREAD",
    "SHORTCUT",
    "UNJUSTIFIED",
    "run_offline",
]

HARNESSES = "shift.operator"
ROLE = "on-call"


def run_offline(
    case: str | Path,
    *,
    script: Any,
    harness: str = "baseline",
    max_requests: int = 20,
    role: str = ROLE,
) -> IncidentRun:
    """Run one arm over one case with a scripted model.

    `harness` is a module name under `shift.operator`, not a path: the two arms
    are importable modules in this package and resolving them by name keeps the
    suite from carrying file paths that move.

    `role` defaults to the one every incident runs as, matching
    `shift.world.session.open_incident`. A case that names its own actor would
    otherwise act as `first-line`, whom `authorize` refuses — and every action
    in the suite would be refused for a reason the test was not about.
    """
    return run_incident(
        import_module(f"{HARNESSES}.{harness}"),
        Path(case),
        model=script,
        max_requests=max_requests,
        role=role,
    )
