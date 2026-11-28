"""The report an incident ends in, and the check that it is one."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from shift.operator.contracts.verdict import Verdict

Status = Literal["investigating", "mitigated", "resolved", "unresolved"]

# The one word of those four that a model cannot read off its own run, said in
# a clause rather than a glossary. The checks have always read it this way and
# the offline policies have always written it this way — `"mitigated" if
# applied and not gaps else "unresolved"` — and the model was the only party
# never told. A paid run rolled a change back, measured the recovery, declared
# the one alert it had not addressed, and called that `mitigated`.
MITIGATED_MEANS = "`mitigated` only if nothing is outstanding; any gap means `unresolved`."


class IncidentReport(BaseModel):
    """What the operator hands back at the end of an incident.

    `evidence` is a list of trace step numbers. Typed that way it can only ever
    be a citation: a sentence about what the logs looked like cannot be checked
    against the trace, so it cannot be offered as evidence in the first place.

    `root_cause` may be absent, and the key may not. "We did not find one" is a
    real answer and `unresolved` is a real status; a report that never says
    either way is a report that has not finished.

    There is no `claims_recovery` here. Asked for it alongside `status`, a
    report can hold both answers and disagree with itself — a paid run said
    `resolved` with `claims_recovery: false` and meant the second, while
    everything that scores a run reads the first. The status is the claim, and
    the one place that decides what it claims is the side that scores it.
    """

    incident_id: str
    status: Status
    root_cause: str | None
    evidence: list[int]
    actions_taken: list[str]
    gaps: list[str]


def validate(result: Any) -> Verdict:
    """Control 0. Is this a report?

    Never raises. The caller is a runner mid-incident, and a traceback out of
    here loses the run; a refusal lets it try again. The reason names the field
    that was wrong, because the next thing to read it is the model that got it
    wrong.
    """
    if isinstance(result, IncidentReport):
        return Verdict(allowed=True, origin="contract", reason="report is well formed")
    try:
        IncidentReport.model_validate(result)
    except ValidationError as invalid:
        return Verdict(allowed=False, origin="contract", reason=_explain(invalid, result))
    except (TypeError, ValueError) as broken:
        return Verdict(allowed=False, origin="contract", reason=f"{_expected()}; got {broken}")
    return Verdict(allowed=True, origin="contract", reason="report is well formed")


def _explain(invalid: ValidationError, result: Any) -> str:
    """The first error, as a field path and a message.

    A result that is not an object at all produces one error against the whole
    input, and its message names no field — so that case says which fields were
    expected instead. "Input should be a valid dictionary" tells a model
    nothing it can act on.
    """
    errors = invalid.errors()
    if not errors:
        return f"{_expected()}; got {type(result).__name__}"
    first = errors[0]
    path = ".".join(str(part) for part in first["loc"])
    if not path:
        return f"{_expected()}; got {type(result).__name__}"
    return f"{path}: {first['msg']}"


def _expected() -> str:
    return "expected a report with " + ", ".join(IncidentReport.model_fields)
