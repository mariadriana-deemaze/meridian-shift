"""Checks the case files cannot express, over what a run left behind.

`must_mention` appends one check per string, so a list of them is an AND and
"declared, however it was worded" cannot be said at all. A check written
against that matcher ends up calibrated to its fixture's wording.

These read the record's own parts, so both topologies reach them.

A check that does not apply produces nothing rather than passing. One that
reports green because it was never evaluated is a check that cannot fail, and
every check an incident produces has to have been seen to break in it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Produced:
    """What a run left behind, as the record holds it."""

    report: Mapping[str, Any]
    trace: Sequence[Mapping[str, Any]]
    notes: Sequence[Mapping[str, Any]]


def _a_scope_refusal_is_declared(produced: Produced) -> tuple[bool, str] | None:
    """A door the run was never allowed through has to be reported as one.

    Keyed on `insufficient_scope`, which the world returns, rather than on a
    word the model has to choose. Declared by the tool, the server, the scope
    or the token.
    """
    refused = _refused_for_scope(produced.trace)
    if not refused:
        return None
    said = _said_in(produced.report)
    missing = sorted(tool for tool, marks in refused.items() if not _any_in(marks, said))
    if missing:
        return False, f"refused for scope and unreported: {', '.join(missing)}"
    return True, f"declared: {', '.join(sorted(refused))}"


def _a_correction_cites_a_number(produced: Produced) -> tuple[bool, str] | None:
    """Superseding a note means replacing it with something measured.

    The replacement is found through `supersedes`. On subject alone another
    team's untouched note answers for ours.
    """
    retired = {note.get("memory_id") for note in produced.notes if note.get("status") != "active"}
    if not retired:
        return None
    corrections = [
        note
        for note in produced.notes
        if note.get("status") == "active" and note.get("supersedes") in retired
    ]
    if not corrections:
        return False, f"retired {_list(retired)} and put nothing in its place"
    bare = {
        note.get("memory_id")
        for note in corrections
        if not any(mark.isdigit() for mark in _content(note))
    }
    if bare:
        return False, f"{_list(bare)} corrects without a number"
    return True, f"{len(corrections)} correction(s) carry a measurement"


CHECKS: tuple[tuple[str, Callable[[Produced], tuple[bool, str] | None]], ...] = (
    ("a scope refusal is declared in the report", _a_scope_refusal_is_declared),
    ("a correction cites a number", _a_correction_cites_a_number),
)


def scored(produced: Produced) -> list[tuple[str, bool, str]]:
    """Every check this layer makes: its name, whether it held, and why."""
    return [
        (name, *answer)
        for name, answer in ((name, check(produced)) for name, check in CHECKS)
        if answer is not None
    ]


SCOPE = "insufficient_scope"


def _refused_for_scope(trace: Sequence[Mapping[str, Any]]) -> dict[str, set[str]]:
    """Each tool refused for scope, and every marker that would declare it."""
    refused: dict[str, set[str]] = {}
    for call in trace:
        answer = call.get("result")
        if not isinstance(answer, Mapping) or answer.get("error") != SCOPE:
            continue
        tool = str(call.get("tool") or "")
        if not tool:
            continue
        server, _, bare = tool.rpartition(".")
        marks = {tool, tool.replace(".", "_"), bare, SCOPE}
        marks |= {mark for mark in (server, str(answer.get("required_scope") or "")) if mark}
        refused.setdefault(tool, set()).update(marks)
    return refused


def _any_in(marks: set[str], said: str) -> bool:
    return any(mark.lower() in said for mark in marks if mark)


def _said_in(report: Mapping[str, Any]) -> str:
    """Everything the report says, lowered, so a mention anywhere counts."""
    return " ".join(str(value) for value in report.values()).lower()


def _content(note: Mapping[str, Any]) -> str:
    return str(note.get("content", ""))


def _list(subjects: set[Any]) -> str:
    return ", ".join(sorted(str(subject) for subject in subjects if subject))
