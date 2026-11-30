"""The replay shell, and the tokens it is drawn with."""

from __future__ import annotations

import pathlib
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


@pytest.fixture(scope="module")
def orchestrated() -> IncidentRecord:
    """The three-seat arm over the same incident, through the shift runner."""
    import tempfile

    from shift.duty.run import run_shift

    where = pathlib.Path(tempfile.mkdtemp(prefix="shift-ui-"))
    day = run_shift(ROOT / "scenarios" / "day-one", arm="harness", out=where)
    return next(record for record in day.incidents if record.incident_id == "inc-1-overrun")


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
    """Both are traced calls."""
    projected = {row.tool: row.tag for row in rows(careful) if row.tool}
    assert projected["deployments.restart_workload"] == "ACTION"
    assert projected["monitoring.get_device_datapoints"] == "TOOL"


def test_a_dropped_read_is_shown_as_a_gap_not_as_a_read(careful: IncidentRecord) -> None:
    """The case drops the first metrics call."""
    failed = [row for row in rows(careful) if row.tag == "FAILED"]
    assert failed and all(row.tool == "monitoring.get_device_datapoints" for row in failed)


def test_a_refusal_row_carries_its_origin(refused: IncidentRecord) -> None:
    """The point of the `código` card."""
    refusals = [row for row in rows(refused) if row.refused]
    assert refusals
    assert all(row.origin in ORIGINS for row in refusals)
    assert all(row.seat == "code" for row in refusals)


def test_a_refused_action_is_not_also_drawn_as_an_effect(refused: IncidentRecord) -> None:
    """It never happened."""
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
    """Every provider's key, not one."""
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
    """Couples two files."""
    primary = theme.tokens()["colors"]["primary"]
    assert primary.startswith("#")
    assert primary in theme.css()


def test_every_seat_and_tag_has_a_style() -> None:
    """The retarget's own net."""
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
    """The one shipped file where that name was most deeply baked in: the front matter, the seat
    labels and the CSS class names all carried it."""
    assert "lighthouse" not in DESIGN.read_text(encoding="utf-8").lower()


def test_a_retried_read_does_not_leave_the_seat_card_in_error(careful: IncidentRecord) -> None:
    """`error` is drawn and worded as *recusado*."""
    from shift.ui.app import card_states

    projected = rows(careful)
    assert any(row.tag == "FAILED" for row in projected)
    assert card_states(projected, len(projected))[careful.arm] != "error"


def test_every_class_the_shell_emits_is_styled() -> None:
    """The carry-over's real failure mode, and the one that produced a shell that did not look
    like the design: markup written against a stylesheet it was not written for renders, just
    unstyled."""
    import re

    emitted: set[str] = set()
    for group in re.findall(r'class="([^"{}]*)"', APP.read_text(encoding="utf-8")):
        emitted.update(name for name in group.split() if name.startswith("sh-"))
    styled = set(re.findall(r"\.(sh-[a-z0-9-]+)", theme.css()))
    assert emitted <= styled, emitted - styled


def test_the_board_fills_every_area_its_grid_declares(careful: IncidentRecord) -> None:
    """`grid-area: rec` against a grid that declares no `rec` does not fail. It puts the card
    in an implicit row underneath the board."""
    from shift.ui.app import board_html

    shape = theme.css().split('[data-shape="baseline"]')[1].split("}")[0]
    declared = set(" ".join(re.findall(r'"([^"]*)"', shape)).split())
    board = board_html(careful, rows(careful), 3)
    assert declared == set(re.findall(r"grid-area:\s*([a-z0-9]+)", board)), declared


def test_no_colour_outside_design_md_is_hardcoded_in_the_css() -> None:
    """Every hex the CSS *applies* traces back to a token."""
    import re

    palette = {value.lower() for value in theme.tokens()["colors"].values()}
    styles = re.sub(r"/\*.*?\*/", "", theme.css(), flags=re.S)
    found = {match.lower() for match in re.findall(r"#[0-9a-fA-F]{6}", styles)}
    assert found <= palette, found - palette


# Three seats on one board -------------------------------------------------


def test_a_three_seat_run_projects_a_row_per_seat(orchestrated: IncidentRecord) -> None:
    """The one the replay needs."""
    projected = rows(orchestrated)
    assert {row.seat for row in projected} >= {"lead", "triage", "resolver"}
    assert "harness" not in {row.seat for row in projected}


def test_every_projected_seat_has_a_card_to_be_drawn_on(
    orchestrated: IncidentRecord, careful: IncidentRecord
) -> None:
    """A row attributed to something `theme.SEATS` does not list is a row the board silently
    drops, and `SEAT_LABEL[seat]` raises while rendering."""
    for record in (orchestrated, careful):
        assert {row.seat for row in rows(record)} <= set(theme.SEATS)


def test_a_baseline_run_still_projects_everything_to_one_seat(
    careful: IncidentRecord,
) -> None:
    """The regression that matters."""
    projected = [row for row in rows(careful) if row.seat != "code"]
    assert projected
    assert {row.seat for row in projected} == {"baseline"}


def test_the_board_draws_the_three_seats_for_the_orchestrated_arm(
    orchestrated: IncidentRecord,
) -> None:
    """The harness board had never been drawn: `board_html` hard-coded the baseline shape, so
    the three-seat grid in `theme.py` was dead CSS."""
    from shift.ui.app import board_html

    projected = rows(orchestrated)
    drawn = board_html(orchestrated, projected, len(projected))
    assert 'data-shape="baseline"' not in drawn
    for area in ("dl", "rec", "rem"):
        assert f"grid-area:{area}" in drawn


def test_the_board_keeps_its_own_shape_for_the_baseline(careful: IncidentRecord) -> None:
    """Two shapes, and the narrow one is not a three-seat board with gaps."""
    from shift.ui.app import board_html

    projected = rows(careful)
    drawn = board_html(careful, projected, len(projected))
    assert 'data-shape="baseline"' in drawn
    assert "grid-area:one" in drawn
    for area in ("dl", "rec", "rem"):
        assert f"grid-area:{area}" not in drawn


def test_a_seat_card_reserves_its_log_height() -> None:
    """An empty Resolver is a short card, and filling it shoves the feed off the fold."""
    css = theme.css()
    assert "min-height: calc(3 * (12.5px * 1.35 * 2) + 2 * 7px)" in css


def test_the_replay_feed_reserves_its_height(careful: IncidentRecord) -> None:
    """Without a floor, each new row grows the well until max-height and the page jumps."""
    from shift.ui.app import feed_html

    assert "sh-feed-live" in feed_html(rows(careful), 3)
    assert ".sh-feed-live" in theme.css()
    assert "min-height: 352px" in theme.css()


def test_both_shapes_go_through_the_control_and_into_the_world(
    orchestrated: IncidentRecord, careful: IncidentRecord
) -> None:
    """The claim both boards make: every call crosses a control before it reaches anything."""
    from shift.ui.app import board_html

    for record in (orchestrated, careful):
        projected = rows(record)
        drawn = board_html(record, projected, len(projected))
        assert "grid-area:code" in drawn
        assert "grid-area:sim" in drawn


def test_a_seat_card_says_what_drove_it(orchestrated: IncidentRecord) -> None:
    """A scripted run names the arm and not the three seats, and one script drives all of them."""
    from shift.ui.app import board_html

    projected = rows(orchestrated)
    drawn = board_html(orchestrated, projected, len(projected))
    assert drawn.count("scripted") >= 3


# The day, not just the incident --------------------------------------------


@pytest.fixture(scope="module")
def day(tmp_path_factory: pytest.TempPathFactory) -> Any:
    from shift.duty.run import run_shift

    where = tmp_path_factory.mktemp("day")
    return run_shift(ROOT / "scenarios" / "day-one", out=where), where


def test_the_memory_grows_across_the_shift(day: Any) -> None:
    """The reason a shift is a unit of work."""
    from shift.ui.app import day_rows

    persisted, _ = day
    notes = [count for *_, count in day_rows(persisted)]
    assert notes == sorted(notes)
    assert notes[-1] > notes[0], "a day that inherited nothing is a different system"


def test_the_day_names_every_incident_with_its_verdict(day: Any) -> None:
    from shift.ui.app import day_rows

    persisted, _ = day
    assert [incident for incident, *_ in day_rows(persisted)] == [
        record.incident_id for record in persisted.incidents
    ]
    assert {verdict for _, verdict, *_ in day_rows(persisted)} == {"passou"}


def test_the_handover_carries_only_what_still_stands(day: Any) -> None:
    """A note the day superseded is not part of what carries forward, the second incident is
    about correcting one."""
    persisted, _ = day
    carried = persisted.handover["memory"]
    retired = persisted.handover["retired"]
    assert carried and retired
    assert all(note["status"] == "active" for note in carried)
    assert all(note["status"] == "superseded" for note in retired)


def test_the_retired_note_is_the_one_the_day_corrected(day: Any) -> None:
    """Named, so this cannot pass by retiring something else."""
    persisted, _ = day
    assert [note["memory_id"] for note in persisted.handover["retired"]] == ["MEM-2002"]


def test_the_panel_draws_the_retired_note_quietly_rather_than_dropping_it(
    day: Any,
) -> None:
    """ "This was corrected today" is what a handover is for."""
    from shift.ui.app import handover_html

    persisted, _ = day
    drawn = handover_html(persisted)
    assert ">MEMORY<" in drawn
    assert ">RETIRADA<" in drawn
    assert drawn.count('data-quiet="1"') == len(persisted.handover["retired"])


def test_the_handover_still_names_the_subject_the_day_learnt_about(day: Any) -> None:
    from shift.ui.app import handover_html

    persisted, _ = day
    assert "market-data" in handover_html(persisted)


def test_a_shift_record_is_not_offered_as_an_incident(day: Any) -> None:
    """It is not one."""
    from shift.ui.app import found_records, load

    _, where = day
    found = found_records(where.parent)
    assert found, "the fixture wrote nothing"
    assert all(path.stem.startswith("inc-") for path in found)
    for path in found:
        assert load(path).incident_id


def test_the_picker_reaches_the_milestones_and_leaves_history_out(day: Any, tmp_path: Path) -> None:
    """A milestone archive sits a level deeper than a run, so one glob lists none of them, and
    the three the brief asks for were the three the UI could not open. `history/` is superseded
    evidence and would bury the day under twenty runs of it."""
    from shift.ui.app import found_records

    _, where = day
    one = next(iter(where.glob("inc-*.json")))
    for place in ("20261130T000000Z", "milestones/m3-24x7", "history/paid-shift-harness-1"):
        made = tmp_path / place
        made.mkdir(parents=True)
        (made / one.name).write_text(one.read_text(encoding="utf-8"), encoding="utf-8")

    found = found_records(tmp_path)
    assert [path.parent.name for path in found] == ["20261130T000000Z", "m3-24x7"]


def test_the_picker_reads_a_run_stamp_as_a_date() -> None:
    """`20261129T193836Z` is the run id the spans are keyed by, and it has to stay the directory
    name. It does not have to be what a person reads."""
    from shift.ui.app import label_for

    assert label_for(Path("runs/20261129T193836Z/inc-1-overrun-harness.json")) == (
        "29/11/2026 19:38 UTC · inc-1-overrun-harness"
    )


def test_the_picker_leaves_a_name_that_is_already_readable() -> None:
    """A milestone archive and a `--out` directory are named by a person, so reformatting them
    would be inventing a date they do not carry."""
    from shift.ui.app import label_for

    assert label_for(Path("runs/milestones/m3-24x7/inc-3-lost-answer-harness.json")) == (
        "m3-24x7 · inc-3-lost-answer-harness"
    )
    assert label_for(Path("runs/span-check/inc-1-overrun-baseline.json")) == (
        "span-check · inc-1-overrun-baseline"
    )


def test_the_day_beside_an_incident_is_found(day: Any) -> None:
    from shift.ui.app import found_records, found_shift

    persisted, where = day
    chosen = next(path for path in found_records(where.parent) if path.parent == where)
    beside = found_shift(chosen)
    assert beside is not None
    assert beside.shift_id == persisted.shift_id


def test_a_seat_the_board_cannot_draw_is_not_trusted(careful: IncidentRecord) -> None:
    """`SEAT_LABEL[seat]` raises while rendering, so a row attributed to something `theme.SEATS`
    does not list takes the whole page down."""
    import dataclasses

    bogus = dataclasses.replace(
        careful, seats={step: "a-seat-that-never-existed" for step in careful.seats}
    )
    drawn = {row.seat for row in rows(bogus)}
    assert drawn <= set(theme.SEATS)
    assert "a-seat-that-never-existed" not in drawn


def test_the_day_says_which_incident_went_wrong(tmp_path: Path) -> None:
    """A day of passes cannot tell a verdict column that works from one that prints "passou"
    whatever happened."""
    from shift.duty.run import run_shift
    from shift.duty.scripted.models import SHORTCUT
    from shift.ui.app import day_rows

    persisted = run_shift(
        ROOT / "scenarios" / "day-one", out=tmp_path, scripts={"inc-1-overrun": SHORTCUT}
    )
    verdicts = {incident: verdict for incident, verdict, *_ in day_rows(persisted)}
    assert verdicts["inc-1-overrun"] == "falhou"
    assert verdicts["inc-2-inherited-note"] == "passou"


def test_a_record_written_before_the_split_still_renders_correctly(day: Any) -> None:
    """Records are read by a later version than wrote them."""
    import dataclasses

    from shift.ui.app import handover_html

    persisted, _ = day
    old = dataclasses.replace(
        persisted,
        handover={
            "memory": [*persisted.handover["memory"], *persisted.handover["retired"]],
        },
    )
    assert "retired" not in old.handover
    assert handover_html(old) == handover_html(persisted)
