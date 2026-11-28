"""Deterministic models for the offline suite. Never written to satisfy a check.

The offline path lives here too, because it is the same thing from the other
end: a run with a scripted model in place of a paid one, every server built in
this process from the incident's own tools. No key, no socket, no money — which
is what lets the whole shift run in CI on every push.

What it drops is transport, never enforcement. The agent reaches the same
servers through the same toolsets and the same gates; only the hop is gone.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from shift.duty.record import Arm
from shift.duty.run import DutyRun, run_arm
from shift.duty.scripted.models import (
    CAREFUL,
    RESTARTS_THE_SERVICE,
    RESTARTS_TWICE,
    ROLLS_BACK_THE_HERRING,
    ROLLS_BACK_UNREAD,
    SHORTCUT,
    SILENT_ABOUT_SCOPE,
    UNJUSTIFIED,
)
from shift.operator.seats import SEATS

__all__ = [
    "CAREFUL",
    "RESTARTS_THE_SERVICE",
    "RESTARTS_TWICE",
    "ROLLS_BACK_THE_HERRING",
    "ROLLS_BACK_UNREAD",
    "SHORTCUT",
    "SILENT_ABOUT_SCOPE",
    "UNJUSTIFIED",
    "run_offline",
]

ROLE = "on-call"


def run_offline(
    case: str | Path,
    *,
    script: Any,
    harness: Arm = "baseline",
    max_requests: int | dict[str, int] = 20,
    role: str = ROLE,
    seats: dict[str, Any] | None = None,
) -> DutyRun:
    """Run one arm over one case with a scripted model.

    `harness` names an arm, which the runner resolves to a module. The two arms
    are importable modules, so resolving by name keeps the suite from carrying
    file paths that move.

    `role` defaults to the one every incident runs as, matching
    `shift.world.session.open_incident`. A case that names its own actor would
    otherwise act as `first-line`, whom `authorize` refuses — and every action
    in the suite would be refused for a reason the test was not about.

    `seats` drives the specialists. The harness arm builds its own agents from
    the seat map, so without this an offline run would reach for two paid
    models and demand a key the suite is not allowed to have. Each seat takes
    `script` unless named.
    """
    from shift.operator.seats import driven_by

    with driven_by({**dict.fromkeys(SEATS, script), **(seats or {})}):
        return run_arm(
            Path(case),
            model=script,
            arm=harness,
            max_requests=max_requests,
            role=role,
        )
