"""The three seats, and which model each one runs on.

The split is the point of the arm: a Lead that orchestrates and never reaches a
server, a Triage that reads and affirms and never acts, a Resolver that acts on
an affirmed cause and holds no memory. Each is its own agent with its own
budget and its own model.

Sonnet for the Lead and Triage, Haiku for the Resolver. The Resolver's job is
the narrow one — take an affirmed cause and apply the remedy named for it —
and that is where a cheaper model is a reasonable bet rather than a saving
taken out of the part that has to reason.
"""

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
    """Drive the seats with these for the length of one run.

    How a scripted model reaches Triage and the Resolver. `run_incident` hands
    one model to `build_agent` and the seats take theirs from the map, so
    without this the offline harness arm would build two paid agents and
    demand a key the suite is not allowed to have.
    """
    token = _DRIVING.set(models)
    try:
        yield
    finally:
        _DRIVING.reset(token)


def seat_models() -> dict[str, Any]:
    """Each seat's `provider:model`, with a per-seat override.

    A function rather than a module-level dict. Read at import the map freezes
    before anything can set a variable, which makes the override untestable
    and quietly dead in a container that sets it after import.

    `SHIFT_MODEL` is deliberately not consulted. It is the baseline arm's
    model, and applying one variable to all three seats would silently discard
    the cheap Resolver, which is the thing the split exists to buy.
    """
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
    """Demand a key for every provider the three seats need, before any run.

    This is the first point where one shift can need **two** providers. With
    the Resolver on another provider, a preflight that checked only the Lead's
    key passes, and the run dies at the first dispatch having already paid for
    the Lead and Triage.

    Deduplicated by model, so the ordinary single-provider case is one check.
    """
    for model in dict.fromkeys(seat_models().values()):
        require_api_key(model)


def providers_needed() -> set[str]:
    """Which providers the current seat map calls for. Read by the probe."""
    return {model.partition(":")[0] for model in seat_models().values()} & set(PROVIDER_KEYS)
