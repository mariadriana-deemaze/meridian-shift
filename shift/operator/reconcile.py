"""The idempotency key, and asking what became of it before acting again.

The key is **derived, never chosen**: `restart_instance:settlement-1` for the
same action on the same target, every time, in any process. That one decision
is what makes an interrupted incident resumable without anything being handed
over. An operator that came back holding nothing recomputes the same key for
the action it is about to take, asks the world what became of it, and finds out
it has already been done.

A key the model picked could not be recomputed, so a restarted operator would
have to be told the keys it chose last time — which means reading them out of
the action log, carrying them in a prompt, and trusting the model to check.
Here nothing is carried and nothing is trusted: the check is Python, it runs
before every action, and the model cannot skip it.

Keys do not need the incident in them. The executor belongs to the incident, so
two incidents never share a key space.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

ALREADY_DONE = "already_done"
STATUS = "operations.action_status"
TIMEOUT = "timeout"


def intent_key(action: str, target: str) -> str:
    """The same key for the same intent, computed rather than remembered.

    `action` is the canonical name — `restart_instance`, not the
    `restart_workload` tool that carried it — because that is the vocabulary
    the world's own action log speaks. A key naming a tool the log never
    mentions is a key nobody reading the log can match to anything.
    """
    return f"{action}:{target}"


async def already_applied(ask: Any, key: str) -> dict[str, Any] | None:
    """What the world says became of this key, if it says it landed.

    `None` when there is nothing to report, including when the question itself
    failed. A door that cannot answer is not evidence that nothing happened,
    but refusing to act on it would strand the incident — so the action goes
    ahead and the key keeps it to one effect anyway.
    """
    answer = await _status(ask, key)
    if answer.get("applied"):
        return {
            "status": ALREADY_DONE,
            "action_id": answer.get("action_id"),
            "idempotency_key": key,
            "detail": f"{answer.get('action')} on {answer.get('target')} was already carried out.",
        }
    return None


async def reconciled(ask: Any, key: str, result: Any) -> dict[str, Any]:
    """The result, or what the world says if the result was a lost answer.

    A timeout does not say whether the action happened, and the two possible
    truths call for opposite next moves. So the question gets asked rather than
    guessed, and the answer replaces the timeout.

    Takes whatever the door returned rather than a mapping, because the shape
    is only knowable here: a tool that answered with something else still has
    to come back as a dict the model can read.
    """
    if not isinstance(result, Mapping):
        return {"result": result}
    found: dict[str, Any] = dict(result)  # pyright: ignore[reportUnknownArgumentType]
    if not _timed_out(found):
        return found
    answer = await _status(ask, key)
    return {**answer, "reconciled_after_timeout": True} if answer else found


async def _status(ask: Any, key: str) -> dict[str, Any]:
    try:
        answer = await ask(STATUS, {"idempotency_key": key})
    except Exception:  # the door is unreachable or refused the question
        return {}
    return dict(answer) if isinstance(answer, Mapping) else {}


def _timed_out(result: Mapping[str, Any]) -> bool:
    error = result.get("error")
    return isinstance(error, str) and TIMEOUT in error.lower()
