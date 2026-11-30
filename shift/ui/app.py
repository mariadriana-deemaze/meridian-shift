"""The replay UI. A viewer over a persisted record, and not a fourth agent."""

from __future__ import annotations

import html
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

import streamlit as st

from shift.duty.record import IncidentRecord, ShiftRecord
from shift.ui import theme
from shift.ui.feed import CODE, Chip, Row, chips, metrics, rows

RUNS = Path(__file__).resolve().parents[2] / "runs"
MILESTONES = "milestones"
# How `_destination` names a run directory, and the run id every span carries.
RUN_STAMP = "%Y%m%dT%H%M%SZ"
READABLE = "%d/%m/%Y %H:%M UTC"
LOG_LINES = 3
FULL = 100
ACTIVE = "active"

BASELINE = "baseline"
LEAD = "lead"
TRIAGE = "triage"
RESOLVER = "resolver"

# How to read the board, and nothing about any one incident. An earlier
# version described `inc-1-overrun` whichever record was picked, which is a
# panel asserting something false about the thing on screen. What each
# incident did is in its own report, its chips and its feed.
WHAT_TO_TRY = """
**Os cartões** são os assentos. O braço orquestrado tem três — um que decide e
dois que alcança; o braço de referência tem um. Ambos passam por **código**
antes de chegar ao **mundo**: é aí que um controlo recusa.

**A linha REJECTED**, em coral, é um controlo a recusar — não o modelo a
desistir. A coluna diz qual deles.

**O cursor** percorre o registo. Os cartões seguem-no, e as setas acendem
quando o fluxo passa por elas.

Na **passagem de turno**, uma nota marcada RETIRADA foi corrigida durante o dia
e não segue para o turno seguinte. Uma delas traz um número de contacto, de
propósito: é o que o mascarador de dados pessoais existe para apanhar antes de
chegar a um modelo ou a uma mensagem.
"""


def found_records(directory: Path = RUNS) -> list[Path]:
    """Every persisted *incident* record: the runs newest first, then the milestone archives.

    An archive sits a level deeper than a run, so one glob cannot reach both.
    `history/` is superseded evidence and is left out, being a picker of its own.
    """
    return _incidents(directory.glob("*/*.json")) + _incidents(
        (directory / MILESTONES).glob("*/*.json")
    )


def label_for(path: Path) -> str:
    """How one record reads in the picker.

    The directory name is the run id the spans are keyed by, so it stays as it
    is on disk; this is only what a person reads. A name that was chosen by a
    person — a milestone archive, or a `--out` directory — is left alone, since
    reformatting it would invent a date it does not carry.
    """
    return f"{_when(path.parent.name)} · {path.stem}"


def _when(directory: str) -> str:
    try:
        return datetime.strptime(directory, RUN_STAMP).strftime(READABLE)
    except ValueError:
        return directory


def _incidents(found: Iterable[Path]) -> list[Path]:
    return sorted((path for path in found if not _is_shift(path)), reverse=True)


def found_shift(beside: Path) -> ShiftRecord | None:
    """The day the chosen incident belongs to, if that day was persisted."""
    for path in sorted(beside.parent.glob("*.json")):
        if _is_shift(path):
            return ShiftRecord.from_json(path.read_text(encoding="utf-8"))
    return None


def _is_shift(path: Path) -> bool:
    """A shift record is named for the day and an arm, never for an incident."""
    return not path.stem.startswith("inc-")


def load(path: Path) -> IncidentRecord:
    return IncidentRecord.from_json(path.read_text(encoding="utf-8"))


def card_states(feed: list[Row], cursor: int) -> dict[str, theme.CardState]:
    """Which card is working, done, waiting or in error at this point."""
    states: dict[str, theme.CardState] = dict.fromkeys(theme.SEATS, "idle")
    for row in feed[:cursor]:
        if row.tag in ("REJECTED", "FAILED"):
            states[row.seat] = "error"
        elif row.tag in ("OPEN", "GAP"):
            states[row.seat] = "waiting"
        else:
            states[row.seat] = "done"
    if 0 < cursor < len(feed):
        current = feed[cursor - 1]
        if states[current.seat] != "error":
            states[current.seat] = "working"
    return states


def last_rows(feed: list[Row], cursor: int, seat: str, limit: int = LOG_LINES) -> list[Row]:
    """This seat's most recent lines, oldest first."""
    mine = [row for row in feed[:cursor] if row.seat == seat]
    return mine[-limit:]


def _log_html(log: list[Row], slots: int) -> str:
    """The most recent lines that fit the card. Height is reserved in CSS."""
    shown = log[:slots]
    if not shown:
        return '<div class="sh-act"><span class="sh-act-text">—</span></div>'
    return "".join(
        f'<div class="sh-act"><span class="sh-tag" data-tag="{row.tag}">{row.tag}</span>'
        f'<span class="sh-act-text">{html.escape(row.text[:180])}</span></div>'
        for row in shown
    )


def card_html(
    seat: str,
    state: theme.CardState,
    model: str,
    log: list[Row],
    area: str,
    *,
    slots: int = LOG_LINES,
) -> str:
    """One seat card: name, state, the model that drove it, its last lines."""
    # Icons are markup and must not be escaped; only the text around them is.
    icon = theme.ICON_CODE if seat == CODE else theme.ICON_MODEL
    entries = _log_html(log, slots)
    return (
        f'<div class="sh-card" data-state="{state}" style="grid-area:{area}">'
        f'<div class="sh-card-head">'
        f'<span class="sh-card-name"><span class="sh-dot"></span>'
        f"{html.escape(theme.SEAT_LABEL[seat])}"
        f'<span class="sh-info" title="{html.escape(theme.SEAT_ROLE[seat])}">'
        f"{theme.ICON_INFO}</span></span>"
        f'<span class="sh-state">{html.escape(theme.STATE_WORD[state])}</span></div>'
        f'<div class="sh-card-model">{icon}<span>{html.escape(model)}</span></div>'
        f'<div class="sh-card-log">{entries}</div>'
        "</div>"
    )


def arrow_html(area: str, glyph: str, live: bool) -> str:
    return (
        f'<div class="sh-slot" style="grid-area:{area}">'
        f'<span class="sh-arrow" data-live="{int(live)}">{glyph}</span></div>'
    )


def board_html(record: IncidentRecord, feed: list[Row], cursor: int) -> str:
    """The seats and the controls, drawn as the flow they actually form."""
    states = card_states(feed, cursor)
    active = feed[cursor - 1].seat if 0 < cursor < len(feed) else ""
    # A card spanning both grid rows is twice as tall and carries more of its
    # log, rather than one line floating in empty space.
    tall = 3

    if record.arm == BASELINE:
        return (
            '<div class="sh-board" data-shape="baseline">'
            + card_html(
                BASELINE,
                states[BASELINE],
                _driving(record, BASELINE),
                last_rows(feed, cursor, BASELINE, tall),
                "one",
                slots=tall,
            )
            + _into_the_world(states, feed, cursor, active, tall)
        )

    # The Lead spans both rows and the two specialists stack beside it, which
    # is the shape of the delegation: one seat that decides, two it reaches.
    return (
        '<div class="sh-board">'
        + card_html(
            LEAD,
            states[LEAD],
            _driving(record, LEAD),
            last_rows(feed, cursor, LEAD, tall),
            "dl",
            slots=tall,
        )
        + arrow_html("ar1", "→", active == TRIAGE)
        + arrow_html("ar2", "→", active == RESOLVER)
        + card_html(
            TRIAGE,
            states[TRIAGE],
            _driving(record, TRIAGE),
            last_rows(feed, cursor, TRIAGE),
            "rec",
        )
        + card_html(
            RESOLVER,
            states[RESOLVER],
            _driving(record, RESOLVER),
            last_rows(feed, cursor, RESOLVER),
            "rem",
        )
        + _into_the_world(states, feed, cursor, active, tall)
    )


def _driving(record: IncidentRecord, seat: str) -> str:
    """What drove this seat, falling back to what drove the arm."""
    named = record.models.get(seat) or record.models.get(record.arm)
    return named or ("—" if record.trace else "sem corrida")


def _into_the_world(
    states: dict[str, theme.CardState], feed: list[Row], cursor: int, active: str, tall: int
) -> str:
    """The tail both shapes share: through `código`, then the world."""
    return (
        arrow_html("ar3", "→", active == CODE)
        + arrow_html("ar4", "→", active == CODE)
        + card_html(
            CODE,
            states[CODE],
            "determinístico",
            last_rows(feed, cursor, CODE, tall),
            "code",
            slots=tall,
        )
        + arrow_html("ar5", "→", active == CODE)
        + '<div class="sh-sim" style="grid-area:sim">MUNDO</div>'
        + "</div>"
    )


def feed_html(feed: list[Row], cursor: int) -> str:
    """The whole feed as one grid, so every column lines up across rows."""
    body = "".join(
        f'<div class="sh-row" data-quiet="{int(row.quiet)}">'
        f'<div class="sh-time">{html.escape(row.time)}</div>'
        f'<div class="sh-actor">{html.escape(row.actor)}</div>'
        f'<div class="sh-tag" data-tag="{row.tag}">{row.tag}</div>'
        f'<div class="sh-text">{html.escape(row.text)}</div>'
        f"</div>"
        for row in feed[:cursor]
    )
    return f'<div class="sh-feed sh-feed-live">{body}</div>'


def chips_html(found: list[Chip]) -> str:
    inner = "".join(
        f'<span class="sh-chip" data-ok="{int(chip.ok)}" title="{html.escape(chip.detail)}">'
        f"{html.escape(chip.label)}</span>"
        for chip in found
    )
    return f'<div class="sh-chips">{inner}</div>'


def metric_html(label: str, value: str, note: str, tone: str) -> str:
    """One tile. The note goes *inside* the box, not loose underneath it."""
    return (
        f'<div class="sh-metric" data-tone="{tone}">'
        f'<div class="sh-metric-label">{html.escape(label.upper())}</div>'
        f'<div class="sh-metric-value">{html.escape(value)}</div>'
        f'<div class="sh-metric-note">{html.escape(note)}</div>'
        f"</div>"
    )


def render_metrics(record: IncidentRecord) -> None:
    """The tiles side by side, one per column."""
    tiles = metrics(record)
    for column, tile in zip(st.columns(len(tiles)), tiles, strict=True):
        with column:
            st.markdown(metric_html(*tile), unsafe_allow_html=True)


def day_rows(day: ShiftRecord) -> list[tuple[str, str, str, int]]:
    """The day as one line per incident: verdict, what it said, what it left."""
    return [
        (
            record.incident_id,
            "passou" if record.passed else ("sem avaliação" if record.passed is None else "falhou"),
            str(record.report.get("status", "—")),
            len(record.memory_after),
        )
        for record in day.incidents
    ]


def day_html(day: ShiftRecord) -> str:
    """One table for the day, plus the notes it hands over."""
    body = "".join(
        f'<div class="sh-row" data-quiet="0">'
        f'<div class="sh-time">{html.escape(incident)}</div>'
        f'<div class="sh-actor">{html.escape(status)}</div>'
        f'<div class="sh-tag" data-tag="{"CONFIRMED" if verdict == "passou" else "OPEN"}">'
        f"{html.escape(verdict)}</div>"
        f'<div class="sh-text">{notes} nota(s) na memória do turno</div>'
        f"</div>"
        for incident, verdict, status, notes in day_rows(day)
    )
    return f'<div class="sh-feed">{body}</div>'


def handover_html(day: ShiftRecord) -> str:
    """What the day leaves for the next one, in the words it wrote."""
    notes = [*day.handover.get("memory", []), *day.handover.get("retired", [])]
    carried = [note for note in notes if note.get("status") == ACTIVE]
    retired = [note for note in notes if note.get("status") != ACTIVE]
    body = "".join(_note_row(note, quiet=False) for note in carried)
    body += "".join(_note_row(note, quiet=True) for note in retired)
    return f'<div class="sh-feed">{body}</div>'


def _note_row(note: dict[str, object], *, quiet: bool) -> str:
    """One note. Retired ones keep the row and lose the emphasis."""
    return (
        f'<div class="sh-row" data-quiet="{int(quiet)}">'
        f'<div class="sh-time">{html.escape(str(note.get("subject", "—")))}</div>'
        f'<div class="sh-actor">{html.escape(str(note.get("author", "—")))}</div>'
        f'<div class="sh-tag" data-tag="{"GAP" if quiet else "MEMORY"}">'
        f"{'RETIRADA' if quiet else 'MEMORY'}</div>"
        f'<div class="sh-text">{html.escape(str(note.get("content", ""))[:200])}</div>'
        f"</div>"
    )


def section(kicker: str) -> None:
    st.markdown(
        f'<div class="sh-section"><div class="sh-kicker">{kicker}</div></div>',
        unsafe_allow_html=True,
    )


def main() -> None:
    st.set_page_config(page_title="Meridian Shift", layout="wide")
    st.markdown(theme.css(), unsafe_allow_html=True)

    title, aside = st.columns([3, 2])
    with title:
        # A `p` and not an `h1`: Streamlit's own heading rules are more
        # specific than a class, so an `h1` here comes out at Streamlit's size
        # and `--sh-mono` never reaches it.
        st.markdown(
            '<div class="sh-kicker">turno · replay</div><p class="sh-title">Meridian Shift</p>',
            unsafe_allow_html=True,
        )
        st.caption("Um visualizador sobre um registo em `runs/`.")
    with aside, st.expander("o que procurar"):
        st.markdown(WHAT_TO_TRY)

    available = found_records()
    if not available:
        st.info(
            "Nenhum registo em `runs/`. Corra "
            "`python -m shift.duty.run --incident inc-1-overrun --arm baseline`."
        )
        return

    chosen = st.selectbox(
        "registo",
        available,
        format_func=label_for,
        label_visibility="collapsed",
    )
    record = load(chosen)
    feed = rows(record)

    # A share rather than a row number. The feeds are different lengths, so a
    # row number means something different in each. The row count sits beside
    # it.
    #
    # Keyed by the record, so switching record resets the cursor. The default
    # is seeded into state before the widget exists: passing both `value` and
    # `key` makes Streamlit warn, since the two disagree on the first rerun.
    # It opens at the end, where the run concluded.
    step = f"cursor-{chosen}"
    st.session_state.setdefault(step, FULL)

    # The scrub sits beside its own label rather than at the far edge of a wide
    # page, where a lone slider reads as an unrelated control. The label is
    # also what `theme.py`'s `:has(.sh-transport)` rule spaces the row by.
    scrub, state = st.columns([3, 2])
    with scrub:
        share = st.slider("passo", 0, FULL, key=step, format="%d%%", label_visibility="collapsed")
    cursor = round(share / FULL * len(feed))
    with state:
        done = cursor >= len(feed)
        tail = "replay completo" if done else f"replay {cursor} / {len(feed)}"
        st.markdown(f'<div class="sh-kicker sh-transport">{tail}</div>', unsafe_allow_html=True)

    st.caption(
        f"{record.incident_id} · {record.arm} · {record.version} @ {record.commit} · "
        f"{record.usage.get('requests', 0)} pedido(s)"
    )

    section("o fluxo")
    st.markdown(board_html(record, feed, cursor), unsafe_allow_html=True)

    section("feed")
    st.markdown(feed_html(feed, cursor), unsafe_allow_html=True)

    section("o turno e o mundo")
    render_metrics(record)
    st.markdown(chips_html(chips(record)), unsafe_allow_html=True)

    day = found_shift(chosen)
    if day is not None:
        section(f"o dia · {day.shift_id} · {day.arm}")
        st.markdown(day_html(day), unsafe_allow_html=True)
        section("a passagem de turno")
        st.markdown(handover_html(day), unsafe_allow_html=True)


# Guarded, and it still runs: Streamlit executes the script under the module
# name `__main__`. Unguarded, importing one projection function to test it
# draws the whole page with no script context attached.
if __name__ == "__main__":
    main()
