"""One verdict type, shared by all five controls."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

Origin = Literal["contract", "justified", "authorize", "gateway", "server"]
Remedy = Literal["approval"]


class Verdict(BaseModel):
    """What a control decided, and which control decided it.

    `origin` is required and is never a bare `str`. An action refused by a gate
    in our own process and one refused by the gateway in another are different
    findings, and a run that cannot tell them apart cannot report either.

    `remedy` is the gate saying what would unblock it, for the one case where
    something can be done about it: an action refused for want of an approval
    is refused differently from one refused because the role may not act at
    all. The caller asks for it rather than inspecting the reason text or
    re-deciding the policy for itself, which would give the gate a second
    opinion to drift from.
    """

    allowed: bool
    origin: Origin
    reason: str
    remedy: Remedy | None = None
