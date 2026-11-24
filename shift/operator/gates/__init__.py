"""Controls 1 and 2, operator-side and before the call leaves."""

from shift.operator.gates.acted import gated, refused
from shift.operator.gates.authorize import authorize
from shift.operator.gates.justified import justified

__all__ = ["authorize", "gated", "justified", "refused"]
