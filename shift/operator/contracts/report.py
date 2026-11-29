"""The report an incident ends in, and the check that it is one."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from shift.operator.contracts.verdict import Verdict

Status = Literal["investigating", "mitigated", "resolved", "unresolved"]

# The one of those four a model cannot read off its own run, said in a clause
# rather than a glossary. The offline policies write it as `"mitigated" if
# applied and not gaps else "unresolved"`, and the checks read it that way.
MITIGATED_MEANS = "`mitigated` only if nothing is outstanding; any gap means `unresolved`."


class IncidentReport(BaseModel):
    """What the operator hands back at the end of an incident."""

    incident_id: str
    status: Status
    root_cause: str | None
    evidence: list[int]
    actions_taken: list[str]
    gaps: list[str]


def validate(result: Any) -> Verdict:
    """Control 0. Is this a report?"""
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
    """The first error, as a field path and a message."""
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
