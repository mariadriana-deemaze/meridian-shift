"""Control 1. Does any evidence point at this action?"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, cast

from shift.operator.client import MirroredCall, TraceMirror
from shift.operator.contracts import Verdict

# Which argument names a call's subject, per server. The mirror holds vendor
# keys because that is what the trace holds, and the component hides under a
# different one on each: `device` on monitoring, `service` on deployments.
# A gate looking only for `component` matches nothing, refuses every correctly
# cited action, and the run fails in a way that reads as model error.
SUBJECT_KEYS = ("device", "service", "instance", "component", "deployment_id", "change_id")


def justified(
    action: str,
    target: str,
    evidence: list[int],
    mirror: TraceMirror,
    component: str | None = None,
) -> Verdict:
    """Affirm only if every cited step was a successful read of this target."""
    if not evidence:
        return _no(f"{action} on {target} cites no trace step")

    subjects = _subjects(target, component)
    known = subjects | _linked(mirror, subjects)
    by_step = {call.step: call for call in mirror.calls if not call.failed}

    for step in evidence:
        call = by_step.get(step)
        if call is None:
            return _no(f"step {step} is not a successful read in the trace")
        if not _about(call, known):
            return _no(
                f"step {step} was {call.tool} on {_subject_of(call) or 'nothing named'}, "
                f"not on {component or target}"
            )

    cited = ", ".join(str(step) for step in evidence)
    return _yes(f"{action} on {target} cites step(s) {cited}")


def _subjects(target: str, component: str | None) -> set[str]:
    """What a read has to have been about for it to justify this action."""
    return {name for name in (target, component) if name}


def _linked(mirror: TraceMirror, subjects: set[str]) -> set[str]:
    """Identifiers the world itself named beside a subject, in one record.

    `get_deployment_diff` answers with a change id and a diff, never the
    service, so the diff of the change under investigation reads as being about
    no subject at all and the most on-point evidence there is gets refused. A
    listing of a service's deployments carries both in one item, which is the
    world asserting the association rather than this gate assuming it. A record
    naming none of the subjects links nothing, so evidence about one component
    still cannot justify an action on another.
    """
    linked: set[str] = set()
    for call in mirror.calls:
        if call.failed:
            continue
        for record in _records(call):
            named = _named_in(record)
            if named & subjects:
                linked |= named
    return linked - subjects


def _records(call: MirroredCall) -> Iterator[Mapping[str, Any]]:
    """The answer, and each row of it when the answer is a listing."""
    answer: Mapping[str, Any] = call.result or {}
    yield answer
    rows = answer.get("items")
    if isinstance(rows, list):
        for row in cast("list[Any]", rows):
            if isinstance(row, Mapping):
                yield cast("Mapping[str, Any]", row)


def _named_in(record: Mapping[str, Any]) -> set[str]:
    return {value for key in SUBJECT_KEYS if isinstance(value := record.get(key), str)}


def _about(call: MirroredCall, subjects: set[str]) -> bool:
    """Was this call about one of these subjects, by argument or by answer?

    `get_alert(alert_id=...)` names its device only in the answer. The answer
    is read at its top level only, so a listing still justifies nothing.
    """
    return any(source.get(key) in subjects for source in _sources(call) for key in SUBJECT_KEYS)


def _sources(call: MirroredCall) -> tuple[Mapping[str, Any], ...]:
    return (call.args, call.result or {})


def _subject_of(call: MirroredCall) -> str | None:
    """What the call was about, for a refusal that names it."""
    for source in _sources(call):
        for key in SUBJECT_KEYS:
            value = source.get(key)
            if isinstance(value, str):
                return value
    return None


def _yes(reason: str) -> Verdict:
    return Verdict(allowed=True, origin="justified", reason=reason)


def _no(reason: str) -> Verdict:
    return Verdict(allowed=False, origin="justified", reason=reason)
