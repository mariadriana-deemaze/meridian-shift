"""Opening one incident from a case file, in one process.

No HTTP, no MCP, no model and no key. `MeridianTools` is called directly here,
which is true only of this phase: from `02-first-line` on, every tool call is an
MCP call.
"""

import re
from pathlib import Path

import pytest

from shift.world.session import open_incident

CASE = Path(__file__).parent / "fixtures" / "cases" / "minimal.yaml"


def test_same_case_twice_produces_the_same_trace() -> None:
    first, second = open_incident(CASE), open_incident(CASE)
    for incident in (first, second):
        incident.tools.read_metrics(component="settlement")
        incident.tools.read_logs(component="settlement")
    assert [call.tool for call in first.tools.trace] == ["read_metrics", "read_logs"]
    assert [call.tool for call in first.tools.trace] == [call.tool for call in second.tools.trace]
    assert first.sim.state.tick == second.sim.state.tick


def test_the_incident_id_comes_from_the_case_not_the_filename(tmp_path: Path) -> None:
    renamed = tmp_path / "something-else.yaml"
    renamed.write_text(CASE.read_text(encoding="utf-8"), encoding="utf-8")
    assert open_incident(renamed).id == "t-minimal"


def test_checks_resolve_as_a_sibling_of_cases() -> None:
    # parent.parent / "checks", the simulator's own rule — not parent / "checks"
    assert open_incident(CASE).checks_path == CASE.parent.parent / "checks" / "t-minimal.yaml"


def test_a_case_with_no_checks_file_opens_and_says_so(tmp_path: Path) -> None:
    orphan = tmp_path / "cases" / "t-minimal.yaml"
    orphan.parent.mkdir()
    orphan.write_text(CASE.read_text(encoding="utf-8"), encoding="utf-8")
    assert open_incident(orphan).checks_path is None


def test_a_missing_case_raises_a_nameable_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        open_incident(tmp_path / "nope.yaml")


def test_an_unparseable_case_raises_a_nameable_error(tmp_path: Path) -> None:
    broken = tmp_path / "broken.yaml"
    broken.write_text("id: [unclosed\n", encoding="utf-8")
    with pytest.raises(ValueError, match=re.escape("broken.yaml")):
        open_incident(broken)


def test_a_case_with_no_id_raises_a_nameable_error(tmp_path: Path) -> None:
    """`load_scenario` does `data.pop("id")`, so a case with no id raises a bare
    KeyError naming 'id' and nothing else. Same class of failure as bad YAML."""
    anonymous = tmp_path / "anonymous.yaml"
    anonymous.write_text("title: no id here\nincident: {summary: x}\n", encoding="utf-8")
    with pytest.raises(ValueError, match=re.escape("anonymous.yaml")):
        open_incident(anonymous)
