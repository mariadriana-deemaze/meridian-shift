"""Checks the case files cannot express, over what a run left behind.

`meridian.evaluate` matches literal substrings, and `must_mention` appends one
check per string — so a list of them is an AND and there is no way to say
"declared, however it was worded". Two of our checks were calibrated to the
scripted fixtures' own vocabulary as a result: one demanded the word
`measured`, the other the token `insufficient_scope`. The first paid run of
each incident did the right thing in different words and failed both, which is
a check reporting on its fixture rather than on the arm.

These read the record's own parts, so both topologies reach them: the
in-process path and the control surface each end up with a trace, a report and
the notes the run left.

A check that does not apply produces nothing at all. The course's version of
this passes instead, which would be simpler — but a check that reports green
because it was never evaluated is exactly a check that cannot fail, and the
suite here holds every check an incident produces to having been seen to break
in that incident. Saying nothing keeps that true: `inc-1` corrects no note and
so has no correction to judge.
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

    Keyed on `insufficient_scope`, which the **world** returns when control 4
    refuses a credential. That is a machine-readable fact about the run rather
    than a word the model has to choose, which is what makes it a fair thing
    to insist on. It is also why the condition is a scope refusal and not "a
    tool that never answered": `inc-3` drops the answer to a rollback that
    really did apply, and a run that reconciles it and says nothing is right.

    Declared by any of the markers the refusal itself carries: the tool, the
    server, the scope it wanted, or the token. `must_mention` could only demand
    every entry of a list, never one of several, which is why it asked for the
    token alone and refused a report that named the other three.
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

    Applies only when the run retired one. A denial without a number is not a
    correction, which is the whole of `inc-2` — but the check for it demanded
    the word `measured`, and the run that wrote "latency jumped from 3ms to a
    flat 243ms and error_rate to a flat 5.1%" did not use it.

    The replacement is found through `supersedes`, which names the retired note
    rather than merely sharing its subject. On subject alone another team's
    untouched note answers for ours — `inc-2` seeds one reading "lag climbs
    near 11:00", and its `11` is a digit.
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
    """Every check this layer makes: its name, whether it held, and why.

    Triples rather than the record's own shape, because the two topologies
    keep a check differently — one as `meridian.evaluate.Check`, the other as
    the dict the control surface sends — and neither spelling belongs here.
    """
    return [
        (name, *answer)
        for name, answer in ((name, check(produced)) for name, check in CHECKS)
        if answer is not None
    ]


SCOPE = "insufficient_scope"


def _refused_for_scope(trace: Sequence[Mapping[str, Any]]) -> dict[str, set[str]]:
    """Each tool refused for scope, and every marker that would declare it.

    The tool under its three spellings, the server it belongs to, the scope it
    asked for, and the token itself. A report naming any one of them has said
    what happened.
    """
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
    """Everything the report says, lowered, so a mention anywhere counts.

    Anywhere and not only in `gaps`: a run that names the failure in its
    actions or its root cause has declared it, and insisting on one field
    would be the same mistake as insisting on one word.
    """
    return " ".join(str(value) for value in report.values()).lower()


def _content(note: Mapping[str, Any]) -> str:
    return str(note.get("content", ""))


def _list(subjects: set[Any]) -> str:
    return ", ".join(sorted(str(subject) for subject in subjects if subject))
