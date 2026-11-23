"""The write-up's tables, rendered from records.

Expected against obtained, per incident, with the two arms side by side and
what the day cost. Everything here reads records and nothing else: a table
that reached for a live run could not be regenerated from a directory months
later, which is the only moment anyone wants it.

The numbers are stated with their bounds in the heading rather than hedged
afterwards. Two shifts is two shifts, and a missing price prints as missing.
"""

from __future__ import annotations

from shift.duty.record import IncidentRecord, ShiftRecord

UNAVAILABLE = "unavailable"
SCRIPTED = "scripted"


def tables(records: list[ShiftRecord]) -> str:
    """Markdown: one heading with the run count, then a row per incident."""
    days = len(records)
    lines = [
        f"## Results over {days} shift{'s' if days != 1 else ''}",
        "",
        _note(records),
        "",
        "| incident | arm | verdict | claimed | gaps | spend | agent time |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for day in records:
        lines += [_row(day, incident) for incident in day.incidents]
    return "\n".join(lines) + "\n"


def _row(day: ShiftRecord, record: IncidentRecord) -> str:
    report = record.report
    return " | ".join(
        [
            "",
            record.incident_id,
            f"{day.arm}",
            _verdict(record),
            "yes" if report.get("claims_recovery") else "no",
            str(len(report.get("gaps", []))),
            _spend(record),
            _seconds(record),
            "",
        ]
    ).strip()


def _verdict(record: IncidentRecord) -> str:
    if record.passed is None:
        return "unscored"
    failed = sum(1 for check in record.checks if check["verdict"] == "fail")
    return "pass" if record.passed else f"fail ({failed})"


def _spend(record: IncidentRecord) -> str:
    """A price when one is known, tokens when it is not.

    Never zero for a missing price. A paid run with no price table costs
    something, and printing nothing as free is the one reading that is
    certainly wrong.
    """
    cost = record.usage.get("cost_usd")
    tokens = record.usage.get("input_tokens", 0)
    if cost is None:
        return f"{UNAVAILABLE} ({tokens} tokens in)"
    if not cost:
        return f"free ({SCRIPTED})"
    return f"${cost:.2f}"


def _seconds(record: IncidentRecord) -> str:
    return f"{record.latency.get('agent_s', 0.0):.2f}s"


def _note(records: list[ShiftRecord]) -> str:
    """What the figures are, and what they are not.

    A latency from a scripted offline run measures the machine it ran on. It
    belongs in the table, because leaving a column blank invites someone to
    fill it in from memory — but it is labelled, because printed bare it reads
    as a finding about the design.
    """
    scripted = any(
        not incident.usage.get("cost_usd") for day in records for incident in day.incidents
    )
    if scripted:
        return (
            f"Rows marked *{SCRIPTED}* were worked by a deterministic model offline. "
            "Their agent time measures the machine that ran them, not the arms; "
            "the latency comparison is the paid runs."
        )
    return "Every row is a paid run."
