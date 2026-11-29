"""The facts an action is judged against, from wherever the world is."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from meridian.agent_runtime import IncidentDeps
from meridian.security import ActionRequest, describe_action

Describer = Callable[[str, str, str | None], dict[str, Any]]

# A ContextVar rather than a module global. A shift runs several incidents in
# one process, and a describer left set by the first would answer for the
# second against an incident that has already closed.
_REMOTE: ContextVar[Describer | None] = ContextVar("remote_describer", default=None)


@contextmanager
def described_by(describer: Describer) -> Iterator[None]:
    """Answer `describe` from somewhere else for the length of one incident."""
    token = _REMOTE.set(describer)
    try:
        yield
    finally:
        _REMOTE.reset(token)


def describe(
    deps: IncidentDeps, action: str, target: str, confirmation_ref: str | None = None
) -> ActionRequest:
    """The same `ActionRequest` either way, so the gates cannot tell them apart."""
    remote = _REMOTE.get()
    if remote is None:
        return describe_action(deps, action, target, confirmation_ref)
    return ActionRequest(**remote(action, target, confirmation_ref))
