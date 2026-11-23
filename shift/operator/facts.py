"""The facts an action is judged against, from wherever the world is.

`describe_action` reads them off a simulator. Over a network the operator has
none, and the facts are all world-owned: whether the target resolves to a
critical component, whether the trading session is open, which approval backs
the request. So it asks.

What comes back is an `ActionRequest` with no verdict in it. The policy stays
in `gates.py` and runs operator-side either way, so both topologies enforce one
set of rules.

A gate the operator calls on itself is a declaration, not an enforcement. It
makes the arm say why it believed it was allowed, deterministically and outside
the model, and puts a refusal in the record. Nothing here stops an arm that
never calls it. That takes a control in front of the resource, on a network the
operator cannot route around, and the gateway does not exist yet.
"""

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
    """The same `ActionRequest` either way, so the gates cannot tell them apart.

    The remote answer is rebuilt through the constructor, so a renamed field
    fails here instead of arriving as a missing key that reads as "not
    critical".
    """
    remote = _REMOTE.get()
    if remote is None:
        return describe_action(deps, action, target, confirmation_ref)
    return ActionRequest(**remote(action, target, confirmation_ref))
