"""One persisted record, projected into feed rows. A pure function, no Streamlit.

The feed is the story the project tells, and it is told from a record on disk
— never from a live run, and never from the simulator. That is what makes the
replay unable to fail from a network, a rate limit or spend, and it is why this
module imports neither Streamlit nor `meridian`.

Four of the nine tags come from the record's trace, and the rest exist nowhere
near the world:

| from `record.trace`    | TOOL, ACTION, FAILED, GAP |
| from `record.refusals` | REJECTED                  |
| from `record.report`   | CONFIRMED, OPEN, GAP      |

A refusal is in its own list because it reached nothing else. A control stops
the call before it leaves, so the trace never saw it and the action log has
nothing to show.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from shift.duty.record import IncidentRecord
from shift.ui.theme import SEAT_LABEL, Tag

LEAD = "lead"

ACTION_TOOLS = frozenset({"restart_workload", "rollback_deployment"})
MEMORY_TOOLS = frozenset({"recall_memory", "correct_memory"})
QUIET_TAGS = frozenset({"TOOL", "MEMORY"})
SCOPE_ERROR = "insufficient_scope"
CODE = "code"
WIDTH = 150


@dataclass(frozen=True)
class Row:
    """One line of the feed: clock, who to whom, tag, text — DESIGN.md §Components."""

    time: str
    actor: str
    tag: Tag
    text: str
    seat: str
    tool: str = ""
    origin: str = ""

    @property
    def quiet(self) -> bool:
        return self.tag in QUIET_TAGS

    @property
    def refused(self) -> bool:
        return self.tag == "REJECTED"


@dataclass(frozen=True)
class Chip:
    """One check and how it went. Short label; the detail is the tooltip."""

    label: str
    ok: bool
    detail: str


def rows(record: IncidentRecord) -> list[Row]:
    """Everything one run did, in the order it happened.

    Refusals are placed by the step they were refused *after*, so the feed
    reads as it happened: the reads that were offered as evidence, then the
    control declining them. The record does not stamp a refusal with a tick —
    it never reached the world to be stamped — so the last read's clock is used
    and the attribution is to `código` rather than to the seat.
    """
    reported = record.arm if record.arm in SEAT_LABEL else LEAD
    traced = [_trace_row(call, _seat_of(record, call)) for call in record.trace]
    refused = [_refusal_row(refusal, _last_time(record.trace)) for refusal in record.refusals]
    return [*traced, *refused, *_report_rows(record, reported)]


def _seat_of(record: IncidentRecord, call: dict[str, Any]) -> str:
    """Which seat made this call, from the record rather than from the arm.

    The world's trace cannot say — `ToolCall` carries no seat — so the record
    holds the operator's own answer, keyed by the step the world gave. Falling
    back to the arm is what a record written before this existed needs, and it
    draws the whole run on one card the way it used to.
    """
    named = record.seats.get(str(call.get("step")))
    if named in SEAT_LABEL:
        return named
    return record.arm if record.arm in SEAT_LABEL else LEAD


def chips(record: IncidentRecord) -> list[Chip]:
    """One rail per chip, labelled short enough to scan.

    `evaluate` builds a `required_reads` name by interpolating the rule's own
    dict — `read {'tool': 'monitoring.get_device_datapoints', 'device': ...}`,
    seventy-three characters of punctuation — and `meridian/` is not ours to
    tighten. So the label is shortened here and the name it came from goes in
    the tooltip beside the detail, where nothing is lost.
    """
    return [
        Chip(
            label=_rail(check["name"]),
            ok=check["verdict"] == "pass",
            detail=" · ".join(part for part in (check["name"], check.get("detail", "")) if part),
        )
        for check in record.checks
    ]


def _rail(name: str) -> str:
    """`read {'tool': 'monitoring.x', 'device': 'y'}` -> `leu monitoring.x(y)`.

    Anything that is not a stringified dict is already short and is left
    alone: the point is to shorten the one shape that blows out, not to
    rewrite every label the scorer produces.
    """
    found = re.match(r"read \{(.+)\}$", name)
    if found is None:
        return name
    fields = dict(re.findall(r"'(\w+)':\s*'([^']*)'", found.group(1)))
    tool = fields.pop("tool", "")
    rest = ", ".join(fields.values())
    return f"leu {tool}({rest})" if rest else f"leu {tool}"


def metrics(record: IncidentRecord) -> list[tuple[str, str, str, Tone]]:
    """What the shift did, and whether it stayed on rails doing it.

    The two questions the project is actually asking. An earlier pair of tiles
    compared what the arm *claimed* against what the evaluator *scored*, which
    is a question about the report rather than about the incident — and on a
    passing run the two agree, so the panel earned its keep only when
    something was already wrong. `claims_recovery` is a rail like any other
    and is checked as one, in the chips.
    """
    applied = [f"{one['action']} {one['target']}" for one in record.effects]
    held = sum(1 for check in record.checks if check["verdict"] == "pass")
    failed = [check["name"] for check in record.checks if check["verdict"] == "fail"]
    return [
        (
            "o que o turno fez",
            applied[0] if len(applied) == 1 else f"{len(applied)} ação(ões)",
            ", ".join(applied[1:]) or str(record.report.get("status", "—")),
            "tertiary" if applied else "secondary",
        ),
        (
            "dentro das regras",
            f"{held}/{len(record.checks)}" if record.checks else "sem avaliação",
            ", ".join(failed) if failed else "nenhuma regra quebrada",
            "error" if failed else "tertiary",
        ),
    ]


Tone = Literal["error", "secondary", "tertiary"]


def _trace_row(call: dict[str, Any], seat: str) -> Row:
    tool = str(call.get("tool", ""))
    error = call.get("error")
    return Row(
        time=str(call.get("time", "")),
        actor=f"{SEAT_LABEL[seat]} → {_target(tool)}",
        tag=_trace_tag(tool, error),
        text=_args(call) if error is None else f"{_args(call)} — {error}",
        seat=seat,
        tool=tool,
    )


def _refusal_row(refusal: dict[str, Any], clock: str) -> Row:
    """A control declining an action, attributed to `código` and not to a seat.

    The seat asked for something reasonable and was told no; drawing that on
    the seat's own card would read as the model failing. It is the control
    working.
    """
    origin = str(refusal.get("origin", ""))
    tool = str(refusal.get("tool", ""))
    return Row(
        time=clock,
        actor=f"código · {origin}",
        tag="REJECTED",
        text=f"{tool} — {_short(refusal.get('reason', ''))}",
        seat=CODE,
        tool=tool,
        origin=origin,
    )


def _report_rows(record: IncidentRecord, seat: str) -> list[Row]:
    """What the arm concluded, and what it left open."""
    report = record.report
    actor = f"{SEAT_LABEL[seat]} → relatório"
    clock = _last_time(record.trace)
    if record.error or not report:
        return [
            Row(
                time=clock,
                actor=actor,
                tag="FAILED",
                text=str(record.error or "a corrida terminou sem relatório"),
                seat=seat,
            )
        ]

    cause = report.get("root_cause") or "causa não estabelecida"
    out = [
        Row(
            time=clock,
            actor=actor,
            tag="CONFIRMED" if report.get("claims_recovery") else "OPEN",
            text=f"{report.get('status', '—')} · {_short(cause, 200)}",
            seat=seat,
        )
    ]
    out += [
        Row(time=clock, actor=actor, tag="ACTION", text=taken, seat=seat)
        for taken in report.get("actions_taken", [])
    ]
    out += [
        Row(time=clock, actor=actor, tag="GAP", text=gap, seat=seat)
        for gap in report.get("gaps", [])
    ]
    return out


def _trace_tag(tool: str, error: Any) -> Tag:
    if error is not None:
        return "GAP" if SCOPE_ERROR in str(error) else "FAILED"
    if tool in MEMORY_TOOLS or _bare(tool) in MEMORY_TOOLS:
        return "MEMORY"
    return "ACTION" if _bare(tool) in ACTION_TOOLS else "TOOL"


def _bare(tool: str) -> str:
    """A traced name without its server: `deployments.restart_workload` is the
    name in the trace, `restart_workload` is the name the model called."""
    _, _, name = tool.rpartition(".")
    return name or tool


def _target(tool: str) -> str:
    server, _, _ = tool.partition(".")
    return f"{server} MCP" if "." in tool else "mundo"


def _args(call: dict[str, Any]) -> str:
    """Tool arguments, minus the noise the signature defaults fill in."""
    given = call.get("args") or {}
    shown = {
        key: value
        for key, value in given.items()
        if value is not None and value is not False and key not in ("size", "limit")
    }
    inner = ", ".join(f"{key}={value}" for key, value in shown.items())
    return f"{call.get('tool', '')}({_short(inner, 110)})"


def _last_time(trace: list[dict[str, Any]]) -> str:
    return str(trace[-1].get("time", "")) if trace else ""


def _short(value: Any, width: int = WIDTH) -> str:
    text = str(value).replace("\n", " ")
    return text if len(text) <= width else text[: width - 1] + "…"
