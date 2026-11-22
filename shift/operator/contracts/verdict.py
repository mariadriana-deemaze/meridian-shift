"""One verdict type, shared by all five controls."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

Origin = Literal["contract", "justified", "authorize", "gateway", "server"]


class Verdict(BaseModel):
    """What a control decided, and which control decided it.

    `origin` is required and is never a bare `str`. An action refused by a gate
    in our own process and one refused by the gateway in another are different
    findings, and a run that cannot tell them apart cannot report either.
    """

    allowed: bool
    origin: Origin
    reason: str
