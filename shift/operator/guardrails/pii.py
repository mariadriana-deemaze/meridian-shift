"""Mask personal data on the way to the model and on the way out."""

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
    # 912 345 678: three groups of three, which no identifier here takes.
    # `2026-11-01` is hyphenated and `06:00` is two groups of two.
    re.compile(r"\b\d{3}[\s.]\d{3}[\s.]\d{3}\b"),
    # 912345678: nine unbroken digits. The longest bare number anything else
    # uses is a four-digit change id.
    re.compile(r"\b\d{9}\b"),
    re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"),
    # ACC-449302: a member's account. `evaluate.py`'s own pii example declares
    # this shape, so a case that seeded one would fail a correct run against a
    # masker that did not know it.
    re.compile(r"\bACC-\d{6}\b"),
)


def mask(text: str) -> str:
    """One string, with anything personal in it replaced."""
    for pattern in PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


def mask_tool_result(result: Any) -> Any:
    """Every string anywhere in a payload, with the shape left alone."""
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
    """Wrap a tool caller so both directions are masked."""

    async def guarded(name: str, args: dict[str, Any], *rest: Any, **options: Any) -> Any:
        result = await call_tool(name, mask_tool_result(args), *rest, **options)
        return mask_tool_result(result)

    return guarded
