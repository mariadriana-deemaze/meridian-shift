"""The three seats, and which model each one runs on."""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from meridian import agent_runtime
from meridian.agent_runtime import PROVIDER_KEYS, require_api_key

LEAD = "lead"
TRIAGE = "triage"
RESOLVER = "resolver"
SEATS = (LEAD, TRIAGE, RESOLVER)

REASONING = "anthropic:claude-sonnet-5"
NARROW = "anthropic:claude-haiku-4-5"

DEFAULTS = {LEAD: REASONING, TRIAGE: REASONING, RESOLVER: NARROW}

# What drives each seat, when something has said so. A ContextVar and not a
# module global: the offline suite runs several incidents in one process, and
# a map left set by one would silently drive the next.
_DRIVING: ContextVar[Mapping[str, Any] | None] = ContextVar("seat_models", default=None)


@contextmanager
def driven_by(models: Mapping[str, Any]) -> Iterator[None]:
    """Drive the seats with these for the length of one run."""
    token = _DRIVING.set(models)
    try:
        yield
    finally:
        _DRIVING.reset(token)


def seat_models() -> dict[str, Any]:
    """Each seat's `provider:model`, with a per-seat override."""
    # Through the module, not by value: the suite stubs
    # `agent_runtime.load_dotenv` so the key tests do not depend on an
    # untracked file, and a name bound at import would slip past that.
    driving = _DRIVING.get()
    if driving is not None:
        return {seat: driving.get(seat, driving.get(LEAD)) for seat in SEATS}
    agent_runtime.load_dotenv()
    return {
        seat: os.getenv(f"SHIFT_MODEL_{seat.upper()}", default)
        for seat, default in DEFAULTS.items()
    }


def require_seat_keys() -> None:
    """Demand a key for every provider the three seats need, before any run."""
    for model in dict.fromkeys(seat_models().values()):
        require_api_key(model)


def providers_needed() -> set[str]:
    """Which providers the current seat map calls for. Read by the probe."""
    return {model.partition(":")[0] for model in seat_models().values()} & set(PROVIDER_KEYS)
