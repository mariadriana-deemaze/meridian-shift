"""Mask personal data on the way to the model and on the way out.

Two directions, one chokepoint. `process_tool_call` sees a call's arguments
before they leave and its result before the model reads it, so `masking` wraps
both halves in the same place rather than leaving every tool that might carry a
phone number to remember on its own.

**The hard constraint is what survives.** `CHG-5102`, `settlement-1`, a step
number and a clock reading are the evidence the gates and every check in the
project are written against. A masker that eats one of them destroys a run
while looking like it is protecting it, so the pattern set is kept small and
the tests assert what is left alone as loudly as what is removed.

**What is covered, and what is deliberately not.** Phone numbers, email
addresses and member account numbers — the three shapes this world can
actually produce, and the two that `evaluate.py`'s own pii example names.

Personal *names* are not masked, and masking them would be a bug rather than a
gap. The only names here are the four actor identities, and `rita.alves` is the
agent: the prompt tells it who it is, every action is attributed to it, and
every memory record and approval carries it as provenance. Redacting an agent's
own name from its own prompt leaves it unable to say who acted.

Member names are not masked either. `NORDBANK` and `ATLAS-SEC` are
institutions, not people.

IBANs and card numbers are out because nothing emits one, and a card pattern
wide enough to catch them starts eating other digit groups. That trade is the
wrong way round here: a masker that destroys evidence fails a correct run while
looking like it is protecting it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

REDACTED = "[redacted]"

# Ordered longest-first so the international form is taken whole rather than
# leaving a `+351` behind when the national pattern matches its tail.
PATTERNS = (
    # +351 912 345 678, +351912345678, +44 20 7123 4567
    re.compile(r"\+\d{1,3}[\s.-]?(?:\d[\s.-]?){7,}\d"),
    # 912 345 678 — three groups of three, which no identifier in the world
    # takes: `2026-11-01` is hyphenated and `06:00` is two groups of two.
    re.compile(r"\b\d{3}[\s.]\d{3}[\s.]\d{3}\b"),
    # 912345678 — nine unbroken digits. The longest bare number anything else
    # uses is a four-digit change id.
    re.compile(r"\b\d{9}\b"),
    re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"),
    # ACC-449302 — a member's account. `evaluate.py`'s own pii example declares
    # this shape, so the evaluator anticipates it even though nothing in the
    # fiction emits one yet. A case that seeded one and declared the pattern
    # would fail a correct run against a masker that did not know it.
    re.compile(r"\bACC-\d{6}\b"),
)


def mask(text: str) -> str:
    """One string, with anything personal in it replaced."""
    for pattern in PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


def mask_tool_result(result: Any) -> Any:
    """Every string anywhere in a payload, with the shape left alone.

    Walks the structure rather than naming keys, so a new tool's payload is
    covered the day it arrives instead of the day somebody remembers it. The
    non-strings come back untouched: a result the model cannot parse is as
    useless as one that leaked.
    """
    if isinstance(result, str):
        return mask(result)
    if isinstance(result, dict):
        return {key: mask_tool_result(value) for key, value in result.items()}
    if isinstance(result, list):
        return [mask_tool_result(item) for item in result]
    if isinstance(result, tuple):
        return tuple(mask_tool_result(item) for item in result)
    return result


def masking(call_tool: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap a tool caller so both directions are masked.

    Outbound **before** the call leaves, so the world records the masked text:
    `evaluate`'s `pii.in_outbound` reads `sim.outbox`, and masking afterwards
    would let the check read exactly what the guardrail was meant to stop.

    Inbound before the model reads the result, which is the only moment it can
    be caught at all.
    """

    async def guarded(name: str, args: dict[str, Any], *rest: Any, **options: Any) -> Any:
        result = await call_tool(name, mask_tool_result(args), *rest, **options)
        return mask_tool_result(result)

    return guarded
