"""The replay shell, and the tokens it is drawn with.

`rows` is a pure function of a persisted record, which is what lets it be
tested headlessly: the projection is where the bugs are, not the layout.

`DESIGN.md` and `shift/ui/theme.py` are the only two files in this repository
that did not originate here. The three token tests are the net under that
carry-over, and each covers a failure that is silent on this machine: a path
that resolves to nothing, a colour inlined into Python, a seat renamed in one
place.
"""

from __future__ import annotations

import re
import socket
from pathlib import Path
from typing import Any, get_args

import pytest

from meridian.agent_runtime import PROVIDER_KEYS
from shift.duty.record import IncidentRecord
from shift.duty.scripted import CAREFUL, ROLLS_BACK_UNREAD, run_offline
from shift.ui import theme
from shift.ui.feed import Row, rows

ROOT = Path(__file__).resolve().parents[1]
INC_1 = ROOT / "scenarios" / "day-one" / "cases" / "inc-1-overrun.yaml"
DESIGN = ROOT / "DESIGN.md"
APP = ROOT / "shift" / "ui" / "app.py"
ORIGINS = {"contract", "justified", "authorize", "gateway", "server"}
LOOPBACK = {"localhost", "127.0.0.1", "::1", ""}


@pytest.fixture(scope="module")
def careful() -> IncidentRecord:
    return run_offline(INC_1, script=CAREFUL).record()


@pytest.fixture(scope="module")
def refused() -> IncidentRecord:
    return run_offline(INC_1, script=ROLLS_BACK_UNREAD).record()


def tags(projected: list[Row]) -> set[str]:
    return {row.tag for row in projected}


def test_a_single_seat_record_projects_its_reads_and_actions(careful: IncidentRecord) -> None:
    projected = rows(careful)
    assert any(row.tool == "monitoring.get_device_datapoints" for row in projected)
    assert any(row.tool == "deployments.restart_workload" for row in projected)


def test_every_row_lands_on_a_real_card(careful: IncidentRecord) -> None:
    """A row attributed to a seat with no card renders nowhere at all."""
    assert all(row.seat in theme.SEATS for row in rows(careful))


def test_every_row_carries_a_tag_the_theme_styles(careful: IncidentRecord) -> None:
    assert tags(rows(careful)) <= set(get_args(theme.Tag))


def test_an_action_is_told_apart_from_a_read(careful: IncidentRecord) -> None:
    """Both are traced calls. Only the tag says which one changed the world."""
    projected = {row.tool: row.tag for row in rows(careful) if row.tool}
    assert projected["deployments.restart_workload"] == "ACTION"
    assert projected["monitoring.get_device_datapoints"] == "TOOL"


def test_a_dropped_read_is_shown_as_a_gap_not_as_a_read(careful: IncidentRecord) -> None:
    """The case drops the first metrics call. A failed read drawn as a
    successful one would make the retry look like an agent reading twice."""
    failed = [row for row in rows(careful) if row.tag == "FAILED"]
    assert failed and all(row.tool == "monitoring.get_device_datapoints" for row in failed)


def test_a_refusal_row_carries_its_origin(refused: IncidentRecord) -> None:
    """The point of the `código` card. A refusal reaches neither the trace nor
    the action log, so the record carries it or the replay cannot show it."""
    refusals = [row for row in rows(refused) if row.refused]
    assert refusals
    assert all(row.origin in ORIGINS for row in refusals)
    assert all(row.seat == "code" for row in refusals)


def test_a_refused_action_is_not_also_drawn_as_an_effect(refused: IncidentRecord) -> None:
    """It never happened. Drawing it twice — once refused, once done — would
    read as a control that argued and then gave way."""
    projected = rows(refused)
    assert not any(row.tag == "ACTION" and not row.refused for row in projected)


def test_the_report_is_the_last_thing_the_feed_shows(careful: IncidentRecord) -> None:
    assert rows(careful)[-1].seat == careful.arm
    assert tags(rows(careful)) & {"OPEN", "CONFIRMED"}


def test_the_checks_are_projected_with_their_verdicts(careful: IncidentRecord) -> None:
    from shift.ui.feed import chips

    assert [chip.ok for chip in chips(careful)] == [True] * len(careful.checks)


def test_the_shell_opens_no_socket_and_needs_no_key(
    careful: IncidentRecord, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every provider's key, not one. The replay is what makes the demo unable
    to fail from spend, a rate limit or a network — so it holds no model."""
    for variable in PROVIDER_KEYS.values():
        monkeypatch.delenv(variable, raising=False)
    resolve = socket.getaddrinfo

    def forbidden(host: Any, *args: Any, **rest: Any) -> Any:
        if str(host) not in LOOPBACK:
            raise AssertionError(f"the shell resolved {host!r}")
        return resolve(host, *args, **rest)

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    assert rows(careful)


def test_the_theme_reads_its_tokens_from_the_shipped_file() -> None:
    """Couples two files. It fails if `DESIGN_PATH` is wrong, if the front
    matter stops parsing, or if someone inlines a colour into Python and the
    token stops reaching the CSS."""
    primary = theme.tokens()["colors"]["primary"]
    assert primary.startswith("#")
    assert primary in theme.css()


def test_every_seat_and_tag_has_a_style() -> None:
    """The retarget's own net. Rename a seat and forget a label, or add a tag
    with no rule, and a card renders unstyled rather than wrong — which reads
    as a layout bug for an hour."""
    for seat in theme.SEATS:
        assert seat in theme.SEAT_LABEL, seat
        assert seat in theme.SEAT_ROLE, seat
    for tag in get_args(theme.Tag):
        assert f'[data-tag="{tag}"]' in theme.css(), tag


def test_every_card_state_has_an_accent() -> None:
    for state in get_args(theme.CardState):
        assert state in theme.STATE_ACCENT
        assert f'[data-state="{state}"]' in theme.css(), state


def test_the_previous_name_is_not_in_the_tokens() -> None:
    """The one shipped file where that name was most deeply baked in: the front
    matter, the seat labels and the CSS class names all carried it."""
    assert "lighthouse" not in DESIGN.read_text(encoding="utf-8").lower()


def test_a_retried_read_does_not_leave_the_seat_card_in_error(careful: IncidentRecord) -> None:
    """`error` is drawn and worded as *recusado*. The case drops one read and
    the retry succeeds, so a card that held the first failure would say the
    seat was refused — about a seat nothing refused. The refusal belongs on
    `código`, which is why that card is drawn apart from the seats."""
    from shift.ui.app import card_states

    projected = rows(careful)
    assert any(row.tag == "FAILED" for row in projected)
    assert card_states(projected, len(projected))[careful.arm] != "error"


def test_every_class_the_shell_emits_is_styled() -> None:
    """The carry-over's real failure mode, and the one that produced a shell
    that did not look like the design: markup written against a stylesheet it
    was not written for renders, just unstyled. A wrapper with no rule laid two
    metric tiles out stacked instead of side by side, and nothing went red."""
    import re

    emitted: set[str] = set()
    for group in re.findall(r'class="([^"{}]*)"', APP.read_text(encoding="utf-8")):
        emitted.update(name for name in group.split() if name.startswith("sh-"))
    styled = set(re.findall(r"\.(sh-[a-z0-9-]+)", theme.css()))
    assert emitted <= styled, emitted - styled


def test_the_board_fills_every_area_its_grid_declares(careful: IncidentRecord) -> None:
    """`grid-area: rec` against a grid that declares no `rec` does not fail —
    it puts the card in an implicit row underneath the board. The shape drawn
    is the baseline one, so its areas are exactly the ones to place."""
    from shift.ui.app import board_html

    shape = theme.css().split('[data-shape="baseline"]')[1].split("}")[0]
    declared = set(" ".join(re.findall(r'"([^"]*)"', shape)).split())
    board = board_html(careful, rows(careful), 3)
    assert declared == set(re.findall(r"grid-area:\s*([a-z0-9]+)", board)), declared


def test_no_colour_outside_design_md_is_hardcoded_in_the_css() -> None:
    """Every hex the CSS *applies* traces back to a token. One typed in by hand
    is a card the wrong green, which looks deliberate.

    Comments are stripped first. One of them names `#CD7E1D` — the colour
    Streamlit darkens `primaryColor` to for its own button theme — and quoting
    the value being corrected is the point of the comment."""
    import re

    palette = {value.lower() for value in theme.tokens()["colors"].values()}
    styles = re.sub(r"/\*.*?\*/", "", theme.css(), flags=re.S)
    found = {match.lower() for match in re.findall(r"#[0-9a-fA-F]{6}", styles)}
    assert found <= palette, found - palette
