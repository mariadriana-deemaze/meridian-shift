"""Deterministic models for the offline suite. Never written to satisfy a check."""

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
    """Run one arm over one case with a scripted model."""
    from shift.operator.seats import driven_by

    with driven_by({**dict.fromkeys(SEATS, script), **(seats or {})}):
        return run_arm(
            Path(case),
            model=script,
            arm=harness,
            max_requests=max_requests,
            role=role,
        )
