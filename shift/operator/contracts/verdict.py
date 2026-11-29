"""One verdict type, shared by all five controls."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

Origin = Literal["contract", "justified", "authorize", "gateway", "server"]
Remedy = Literal["approval"]


class Verdict(BaseModel):
    """What a control decided, and which control decided it."""

    allowed: bool
    origin: Origin
    reason: str
    remedy: Remedy | None = None
