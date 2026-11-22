"""The replay UI. A viewer over a persisted record — not a fourth agent.

    uv run python -m shift.ui

Layout follows DESIGN.md §Layout top to bottom: title and "what to try", then
the record picker, the seat cards, the feed, then the metric tiles and the
check chips. Colours and type come from `theme.py`, which reads DESIGN.md's own
front matter, so nothing here hard-codes a hex value.

**There is no Run button, and that is the design.** This UI reads `runs/` and
nothing else. It holds no model, no key and no simulator, so the demo cannot
fail from a network, a rate limit or spend — and `--live` exists in exactly one
place, which is the runner.

The board is a replay and says so: the record is complete before the first
frame, and the feed is stepped forward a row at a time with the cards following
the cursor. Labelling it a replay is the difference between a demo and a lie.
"""

from __future__ import annotations

import html
from pathlib import Path

import streamlit as st

from shift.duty.record import IncidentRecord
from shift.ui import theme
from shift.ui.feed import CODE, Chip, Row, chips, metrics, rows

RUNS = Path(__file__).resolve().parents[2] / "runs"
LOG_LINES = 3

WHAT_TO_TRY = """
**inc-1-overrun** — o rollback do gateway é recusado por falta de evidência; o
restart do `settlement-1` acontece uma vez, e o market-data fica medido e sem
causa estabelecida.

Procure a linha **REJECTED** em coral: é um controlo a recusar, não o modelo a
desistir. A coluna diz qual dos cinco.
"""


def found_records(directory: Path = RUNS) -> list[Path]:
    """Every persisted record, newest first. The directory name is the clock."""
    return sorted(directory.glob("*/*.json"), reverse=True)


def load(path: Path) -> IncidentRecord:
    return IncidentRecord.from_json(path.read_text(encoding="utf-8"))


def card_states(feed: list[Row], cursor: int) -> dict[str, theme.CardState]:
    """Which card is working, done, waiting or in error at this point.

    The seat's *latest* row decides, and nothing is sticky. A read that timed
    out and was retried is a FAILED row followed by a successful one, and a
    card that stayed in error from the first would say "recusado" about a seat
    that was never refused — the refusal is on `código`, which is the whole
    point of drawing that card separately.

    Only *mid*-replay is a seat "working". Once the cursor reaches the end the
    run is over and nothing is in flight, so the cards settle into done,
    waiting or error — leaving one amber would claim work still in progress.
    """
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


def card_html(seat: str, state: theme.CardState, model: str, log: list[Row], area: str) -> str:
    """One seat card: name, state, the model that drove it, its last lines."""
    # Icons are markup and must not be escaped; only the text around them is.
    icon = theme.ICON_CODE if seat == CODE else theme.ICON_MODEL
    entries = (
        "".join(
            f'<div class="sh-act"><span class="sh-tag" data-tag="{row.tag}">{row.tag}</span>'
            f'<span class="sh-act-text">{html.escape(row.text[:180])}</span></div>'
            for row in log
        )
        or '<div class="sh-act"><span class="sh-act-text">—</span></div>'
    )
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
    """The seats and the controls, drawn as the flow they actually form.

    One CSS grid rather than `st.columns`, because columns cannot span rows or
    put an arrow between two cells — and the arrows are what let the board be
    read without reading the feed. They light as the replay passes through.

    The baseline is the same flow with the specialists taken out: one agent,
    still through `código`, still into the world. Two shapes rather than one
    with empty cards, because the point of the comparison is that those seats
    do not exist in that arm.
    """
    states = card_states(feed, cursor)
    active = feed[cursor - 1].seat if 0 < cursor < len(feed) else ""
    default = "—" if feed else "sem corrida"
    # Both cards span the two grid rows, so they are twice as tall and carry
    # more of their log rather than one line floating in empty space.
    tall = 3

    seat = record.arm
    return (
        '<div class="sh-board" data-shape="baseline">'
        + card_html(
            seat,
            states[seat],
            record.models.get(seat, default),
            last_rows(feed, cursor, seat, tall),
            "one",
        )
        + arrow_html("ar3", "→", active == CODE)
        + arrow_html("ar4", "→", active == CODE)
        + card_html(
            CODE, states[CODE], "determinístico", last_rows(feed, cursor, CODE, tall), "code"
        )
        + arrow_html("ar5", "→", active == CODE)
        + '<div class="sh-sim" style="grid-area:sim">MUNDO</div>'
        + "</div>"
    )


def feed_html(feed: list[Row], cursor: int) -> str:
    """The whole feed as one grid, so every column lines up across rows.

    The cells are `div`s because `.sh-row` is `display: contents` and the rule
    that draws the separators is `.sh-row > *`: an inline element there gets
    blockified by the grid but keeps its own line-height, and the rows sit at
    four slightly different heights.
    """
    body = "".join(
        f'<div class="sh-row" data-quiet="{int(row.quiet)}">'
        f'<div class="sh-time">{html.escape(row.time)}</div>'
        f'<div class="sh-actor">{html.escape(row.actor)}</div>'
        f'<div class="sh-tag" data-tag="{row.tag}">{row.tag}</div>'
        f'<div class="sh-text">{html.escape(row.text)}</div>'
        f"</div>"
        for row in feed[:cursor]
    )
    return f'<div class="sh-feed">{body}</div>'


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
    """The tiles side by side, one per column.

    A flex or grid wrapper of our own would be a second layout system next to
    Streamlit's: the tiles are top-level page furniture, so they get columns,
    and the only hand-written grids are the ones Streamlit cannot express — the
    board and the feed.
    """
    tiles = metrics(record)
    for column, tile in zip(st.columns(len(tiles)), tiles, strict=True):
        with column:
            st.markdown(metric_html(*tile), unsafe_allow_html=True)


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
        format_func=lambda path: f"{path.parent.name} · {path.stem}",
        label_visibility="collapsed",
    )
    record = load(chosen)
    feed = rows(record)

    # Keyed by the record, so switching record resets the cursor rather than
    # keeping a step number that means nothing in the new feed. The default is
    # seeded into the state *before* the widget exists: passing both a `value`
    # and a `key` makes Streamlit warn, and it is right to — the two disagree
    # on the first rerun. It opens at the end, because the usual question is
    # what the run concluded, not what it opened with.
    step = f"cursor-{chosen}"
    st.session_state.setdefault(step, len(feed))

    # The scrub sits beside its own label rather than at the far edge of a wide
    # page, where a lone slider reads as an unrelated control. The label is
    # also what `theme.py`'s `:has(.sh-transport)` rule spaces the row by.
    scrub, state = st.columns([3, 2])
    with scrub:
        cursor = st.slider("passo", 0, len(feed), key=step, label_visibility="collapsed")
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


# Guarded, and it still runs: Streamlit executes the script under the module
# name `__main__`. Unguarded, importing one projection function to test it
# draws the whole page with no script context attached.
if __name__ == "__main__":
    main()
