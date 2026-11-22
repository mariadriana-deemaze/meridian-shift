"""Control 0. Result models only; no I/O and no simulator."""

from shift.operator.contracts.report import IncidentReport, Status, validate
from shift.operator.contracts.verdict import Origin, Verdict

__all__ = ["IncidentReport", "Origin", "Status", "Verdict", "validate"]
