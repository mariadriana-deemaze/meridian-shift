"""Control 1. Does any evidence point at this action?"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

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
    """Affirm only if every cited step was a successful read of this target.

    `action` and `target` are canonical — `restart_instance`, `settlement-1` —
    because the gates run before the call is shaped for any server. `component`
    is the component that target belongs to, which is a world fact: it comes
    from `describe_action`, so the operator never re-derives it from the
    fragments it happens to hold.
    """
    if not evidence:
        return _no(f"{action} on {target} cites no trace step")

    subjects = _subjects(target, component)
    by_step = {call.step: call for call in mirror.calls if not call.failed}

    for step in evidence:
        call = by_step.get(step)
        if call is None:
            return _no(f"step {step} is not a successful read in the trace")
        if not _about(call, subjects):
            return _no(
                f"step {step} was {call.tool} on {_subject_of(call) or 'nothing named'}, "
                f"not on {component or target}"
            )

    cited = ", ".join(str(step) for step in evidence)
    return _yes(f"{action} on {target} cites step(s) {cited}")


def _subjects(target: str, component: str | None) -> set[str]:
    """What a read has to have been about for it to justify this action.

    The component counts as well as the instance: a read of `settlement` is how
    an engineer finds out `settlement-1` needs restarting, and demanding a read
    of the instance itself would refuse the ordinary path.
    """
    return {name for name in (target, component) if name}


def _about(call: MirroredCall, subjects: set[str]) -> bool:
    """Was this call about one of these subjects — by argument or by answer?

    `get_alert(alert_id=...)` names no component in its arguments and names
    one in its answer, and it is the most on-point read there is about that
    device. Judging arguments alone refuses it, and the symptom reads as model
    error in the same way the `component`-against-`device` key confusion does.

    The answer is read at its top level only, so a listing still justifies
    nothing: it answers about many subjects and carries none of them as the
    one thing it was about.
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
