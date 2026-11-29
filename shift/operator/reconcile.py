"""The idempotency key, and asking what became of it before acting again."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

ALREADY_DONE = "already_done"
STATUS = "operations.action_status"
TIMEOUT = "timeout"


def intent_key(action: str, target: str) -> str:
    """The same key for the same intent, computed rather than remembered."""
    return f"{action}:{target}"


async def already_applied(ask: Any, key: str) -> dict[str, Any] | None:
    """What the world says became of this key, if it says it landed."""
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
    """The result, or what the world says if the result was a lost answer."""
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
