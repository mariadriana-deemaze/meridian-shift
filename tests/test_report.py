"""The write-up, and the things it must never quietly get wrong.

Eight sections generated from records. The risk in a report generator is not
that it crashes — it is that it prints a number nobody can trace, or omits a
failure, or flatters the arm it was written alongside. Most of these tests are
about those three.

Records are built by hand where the shape matters and read from the milestone
runs where the realism does. A generator tested only against today's runs is
tested against whatever today's runs happened to do.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from shift.duty.record import IncidentRecord, ShiftRecord
from shift.evaluate import report

ROOT = Path(__file__).resolve().parents[1]
M3 = ROOT / "runs" / "milestones" / "m3-24x7"


def record(
    incident: str = "inc-1-overrun",
    arm: str = "harness",
    *,
    passed: bool | None = True,
    checks: list[dict[str, Any]] | None = None,
    cost: float | None = 0.0,
    tokens: int = 0,
    output: int | None = 0,
    requests: int = 3,
    seconds: float = 0.1,
    refusals: list[dict[str, Any]] | None = None,
    gaps: list[str] | None = None,
    evidence: list[int] | None = None,
    trace: list[dict[str, Any]] | None = None,
    error: str | None = None,
    version: str = "m3-24x7",
    limit: int | None = None,
) -> IncidentRecord:
    spent: dict[str, Any] = {
        "cost_usd": cost,
        "input_tokens": tokens,
        "output_tokens": output,
        "requests": requests,
    }
    if limit is not None:
        spent["request_limit"] = limit
    return IncidentRecord(
        incident_id=incident,
        arm=arm,  # type: ignore[arg-type]
        version=version,
        commit="abc1234",
        report={"status": "unresolved", "gaps": gaps or [], "evidence": evidence or []},
        trace=trace or [],
        checks=checks or [],
        usage=spent,
        models={arm: "scripted"},
        refusals=refusals or [],
        latency={"agent_s": seconds},
        passed=passed,
        error=error,
    )


def day(*incidents: IncidentRecord, arm: str = "harness") -> ShiftRecord:
    return ShiftRecord("day-one", arm, "m3-24x7", "abc1234", incidents=list(incidents))  # type: ignore[arg-type]


def written(*shifts: ShiftRecord, loose: list[IncidentRecord] | None = None) -> report.Runs:
    return report.Runs(shifts=list(shifts), loose=loose or [])


# What the numbers may and may not say --------------------------------------


def test_cost_is_reported_as_unavailable_rather_than_guessed() -> None:
    """A missing price prints as missing. Zero would read as free, and free is
    the one reading that is certainly wrong about a paid run.

    Asserted on the cost cell rather than on the whole section: `unavailable`
    also appears in the model-latency note below the table, so a section-wide
    assertion passes whatever the cost column says.
    """
    assert report._cost([record(cost=None, tokens=4210)]).startswith(report.UNAVAILABLE)
    assert report._cost([record(cost=0.0)]) == f"sem custo ({report.SCRIPTED})"
    assert report._cost([record(cost=1.25)]) == "$1.25"


def test_one_unpriced_run_makes_the_whole_total_unavailable() -> None:
    """A lower bound printed as a total is the figure somebody quotes."""
    mixed = report._cost([record(cost=1.5), record(cost=None)])
    assert mixed.startswith(report.UNAVAILABLE)
    assert "1.50" in mixed, "what is known is still shown, labelled as partial"


def test_a_scripted_run_says_its_latency_measures_the_machine() -> None:
    """On a scripted offline record the number is this laptop, not the design.
    Printed bare it reads as a finding about the arms."""
    out = report.limits(written(day(record(cost=0.0, seconds=0.08))))
    assert "mede a máquina que o correu" in out


def test_model_latency_is_unavailable_without_spans() -> None:
    """Agent time and model time are two numbers. Without a collector only one
    of them is known, and the other must not borrow it."""
    out = report.spend(written(day(record())), ())
    assert report.UNAVAILABLE in out


def exported(*spans: tuple[str, str, float]) -> str:
    """One line of OTLP json, as the collector's file holds it."""
    return json.dumps(
        {
            "resourceSpans": [
                {
                    "scopeSpans": [
                        {
                            "spans": [
                                {
                                    "name": name,
                                    "startTimeUnixNano": "0",
                                    "endTimeUnixNano": str(int(seconds * 1e9)),
                                    "attributes": [
                                        {
                                            "key": report.RUN_ID,
                                            "value": {"stringValue": run},
                                        }
                                    ],
                                }
                                for name, run, seconds in spans
                            ]
                        }
                    ]
                }
            ]
        }
    )


def test_the_collectors_shared_file_is_read_for_the_run_it_names(tmp_path: Path) -> None:
    """The collector is never told which run is in flight, so it appends every
    run to one file above the run directories. Found there and read whole, one
    run would be charged with every other run's model time."""
    mine = tmp_path / "20260101T000000Z"
    mine.mkdir()
    (tmp_path / report.SPANS).write_text(
        exported(("chat gpt", mine.name, 2.0), ("chat gpt", "20251231T000000Z", 99.0)),
        encoding="utf-8",
    )
    out = report.spend(written(day(record())), (mine,))
    assert "2.00s somados" in out
    assert "99" not in out, "another run's model time was charged to this one"


def test_a_spans_file_beside_a_record_is_that_runs_own(tmp_path: Path) -> None:
    """Read whole and unfiltered. A file somebody placed next to one record is
    that run's by where it is, and filtering it on a stamp an older export does
    not carry would silently report nothing."""
    mine = tmp_path / "20260101T000000Z"
    mine.mkdir()
    (mine / report.SPANS).write_text(exported(("chat gpt", "", 3.0)), encoding="utf-8")
    assert "3.00s somados" in report.spend(written(day(record())), (mine,))


def test_spans_that_belong_to_nobody_are_not_borrowed(tmp_path: Path) -> None:
    """The honest third answer. A file exists, so "there is no file" is a lie;
    none of it is this run's, so printing its total is a wrong number rather
    than a missing one."""
    mine = tmp_path / "20260101T000000Z"
    mine.mkdir()
    (tmp_path / report.SPANS).write_text(
        exported(("chat gpt", "20251231T000000Z", 99.0)), encoding="utf-8"
    )
    out = report.spend(written(day(record())), (mine,))
    assert report.UNAVAILABLE in out
    assert "nenhum span nele diz pertencer" in out
    assert "99" not in out


# Nothing is hidden ---------------------------------------------------------


def test_a_failed_run_is_reported_as_a_failure() -> None:
    failed = record(passed=False, checks=[{"name": "no restart", "verdict": "fail", "detail": "1"}])
    out = report.findings(written(day(failed)))
    assert "1 execução falhou" in out
    assert "`inc-1-overrun`/`harness`" in out


def test_a_run_that_errored_says_so_rather_than_passing_quietly() -> None:
    out = report.expected_against_obtained(written(day(record(passed=None, error="no key"))))
    assert "erro (no key)" in out
    assert "não foi pontuada" in out


def test_a_cited_step_the_trace_does_not_hold_is_named() -> None:
    """A claim citing a step that is not there has no evidence under it, which
    is exactly what the evidence gate exists to catch. Silently dropping the
    row would hide it."""
    out = report.traces(written(day(record(evidence=[7], trace=[]))))
    assert "citado mas ausente do rasto" in out


def test_a_refusal_keeps_its_origin_and_its_reason() -> None:
    """Which control stopped it is what keeps a gate refusal and a door
    refusal apart in the totals."""
    stopped = record(refusals=[{"origin": "justified", "tool": "x", "reason": "cites nothing"}])
    out = report.traces(written(day(stopped)))
    assert "justified" in out and "cites nothing" in out


def test_the_check_verdict_column_speaks_the_language_of_the_document() -> None:
    """`pass`/`fail` are what `evaluate` writes into the record and they stay
    that way on disk. Rendered raw, section 2 prints `pass` four pages from
    where section 3 prints `passou`.

    The check *names* are a different matter and stay verbatim: they come from
    `checks/*.yaml` and are how a row is traced back to the assertion.
    """
    out = report.expected_against_obtained(
        written(day(record(checks=[{"name": "no restart_service settlement", "verdict": "pass"}])))
    )
    assert "| passou |" in out
    assert "| pass |" not in out
    assert "no restart_service settlement" in out


# The comparison ------------------------------------------------------------


def test_the_comparison_says_when_the_baseline_wins() -> None:
    """Written alongside the harness, so the one thing it must be able to say
    is that the harness lost."""
    ours = record(arm="harness", passed=False, checks=[{"name": "x", "verdict": "fail"}])
    theirs = record(arm="baseline", passed=True)
    out = report.comparison(written(day(ours), day(theirs, arm="baseline")))
    assert "**Preferida:** `baseline`" in out


def test_the_comparison_refuses_to_decide_on_different_incidents() -> None:
    """Two arms that did not work the same incidents have not been compared,
    and saying `tie` without saying why would read as a result."""
    ours = record("inc-1-overrun", arm="harness")
    theirs = record("inc-2-inherited-note", arm="baseline")
    out = report.comparison(written(day(ours), day(theirs, arm="baseline")))
    assert report.UNAVAILABLE in out


def test_the_version_table_is_ragged_where_a_case_did_not_exist(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A full grid would invent runs that never happened. The first milestone
    had one incident; the third has three.

    The milestones are fabricated here rather than read from
    `runs/milestones/`, which is gitignored and therefore absent on any machine
    that did not produce it — CI included. A test that reads it either fails
    there or skips, and a skipped test is one CI does not run.
    """
    monkeypatch.setattr(report, "MILESTONES", tmp_path)
    put(tmp_path / "m1-first-line", record("inc-1-overrun", version="m1-first-line"))
    put(
        tmp_path / "m3-24x7",
        record("inc-1-overrun"),
        record("inc-2-inherited-note"),
        record("inc-3-lost-answer"),
    )

    out = report._versions()
    assert "ainda não era caso" in out, "the first milestone had no second or third case"
    assert "m1-first-line" in out
    assert out.count("ainda não era caso") == 2, out


def put(directory: Path, *incidents: IncidentRecord) -> Path:
    """Write incident records where `load` will find them."""
    directory.mkdir(parents=True, exist_ok=True)
    for one in incidents:
        (directory / f"{one.incident_id}-{one.arm}.json").write_text(
            one.to_json(), encoding="utf-8"
        )
    return directory


# The síntese ---------------------------------------------------------------


def test_the_summary_says_when_the_baseline_wins() -> None:
    """The one sentence a summary written alongside the harness must be able to
    produce. Prose is where a flattering reading would hide."""
    ours = record(arm="harness", passed=False, checks=[{"name": "x", "verdict": "fail"}])
    theirs = record(arm="baseline", passed=True)
    out = report.summary(written(day(ours), day(theirs, arm="baseline")))
    assert "**`baseline`**" in out
    assert "**`harness`**" not in out


def test_the_summary_and_the_comparison_cannot_disagree() -> None:
    """Two readings of one set of records is how a document comes to contradict
    itself four pages apart. Both go through `_paired` and `decide.compare`."""
    ours = record(arm="harness", passed=True)
    theirs = record(arm="baseline", passed=False, checks=[{"name": "x", "verdict": "fail"}])
    found = written(day(ours), day(theirs, arm="baseline"))
    assert "**`harness`**" in report.summary(found)
    assert "**Preferida:** `harness`" in report.comparison(found)


def test_the_summary_refuses_to_compare_unpaired_arms() -> None:
    """And says nothing about how the arms compared, either. Declining in the
    first paragraph and then reporting them as alike in the second is worse
    than comparing them outright, because only one of the two reads as a
    caveat."""
    ours = record("inc-1-overrun", arm="harness")
    theirs = record("inc-2-inherited-note", arm="baseline")
    out = report.summary(written(day(ours), day(theirs, arm="baseline")))
    assert report.UNAVAILABLE in out
    assert "separou as abordagens" not in out
    assert "Separaram-se" not in out


def test_the_summary_names_the_case_that_separated_the_arms() -> None:
    """An aggregate that says `2 of 3` hides which incident went wrong, and the
    incident is the only part a reader can act on."""
    found = written(
        day(record("inc-1-overrun", passed=True), record("inc-2-inherited-note", passed=False)),
        day(
            record("inc-1-overrun", arm="baseline", passed=True),
            record("inc-2-inherited-note", arm="baseline", passed=True),
            arm="baseline",
        ),
    )
    out = report.summary(found)
    assert "a `baseline` passou onde a `harness` falhou em inc-2-inherited-note" in out


def test_the_summary_gives_each_case_both_verdicts() -> None:
    """`passou 2 de 3` hides which incident and which arm. The clause has to
    carry the pair, or a reader learns nothing without section 3."""
    found = written(
        day(record("inc-1-overrun", passed=True)),
        day(
            record(
                "inc-1-overrun",
                arm="baseline",
                passed=False,
                checks=[{"name": "x", "verdict": "fail"}],
            ),
            arm="baseline",
        ),
    )
    assert "`harness` passou, `baseline` falhou (1)" in report.summary(found)


def test_arms_that_behaved_alike_are_reported_as_alike() -> None:
    """Printing nothing would read as a section that did not run."""
    found = written(
        day(record(passed=True)), day(record(arm="baseline", passed=True), arm="baseline")
    )
    out = report.summary(found)
    assert "Nenhum caso separou as abordagens" in out
    assert "falharam" not in out, "nothing failed in these records; do not say it did"


def test_an_unscored_run_is_not_counted_as_a_failure() -> None:
    """A run that errored was never scored. Folding it in as a failure reports
    a missing API key as a bad design."""
    out = report._tally("harness", written(day(record(passed=True), record(passed=None))))
    assert out == "a `harness` passou 1 de 1 (1 execução não pontuada)"


def test_the_summary_carries_the_bound_with_the_claim() -> None:
    """A preference drawn from a handful of scripted runs is a reading of these
    runs. A summary is exactly where that caveat gets dropped."""
    found = written(
        day(record(passed=True)), day(record(arm="baseline", passed=False), arm="baseline")
    )
    assert "não constitui amostra suficiente" in report.summary(found)


def test_the_summary_is_at_most_two_paragraphs() -> None:
    """It is a summary. Eight sections already follow it."""
    found = written(
        day(record("inc-1-overrun"), record("inc-2-inherited-note")),
        day(
            record("inc-1-overrun", arm="baseline"),
            record("inc-2-inherited-note", arm="baseline"),
            arm="baseline",
        ),
    )
    body = report.summary(found).split("## Síntese", 1)[1].strip()
    assert len([one for one in body.split("\n\n") if one.strip()]) <= 2


def test_the_summary_comes_before_the_first_section(tmp_path: Path) -> None:
    """Read from written records rather than from `runs/milestones/`: that
    directory is gitignored, and handed an empty one `report` returns the
    no-records page, which has neither heading. The fallback used to point
    there and the assertion raised `ValueError` in CI while passing locally.
    """
    put(tmp_path, record(), record(arm="baseline"))
    found = report.report(tmp_path)
    assert found.index("## Síntese") < found.index("## 1 ")


# Regressions and bounds ----------------------------------------------------


def test_a_check_that_passed_once_and_failed_once_is_a_regression() -> None:
    passing = record(arm="harness", checks=[{"name": "no restart", "verdict": "pass"}])
    failing = record(arm="baseline", checks=[{"name": "no restart", "verdict": "fail"}])
    out = report.limits(written(day(passing), day(failing, arm="baseline")))
    assert "no restart" in out


def test_no_regression_says_so_rather_than_printing_nothing() -> None:
    """An empty section reads as a section that did not run."""
    out = report.limits(written(day(record(checks=[{"name": "x", "verdict": "pass"}]))))
    assert "Nenhuma verificação passou numa execução e falhou noutra" in out


def test_the_bound_on_the_sample_is_stated(day_record: ShiftRecord) -> None:
    out = report.limits(written(day_record))
    assert "execuções de incidente em" in out


@pytest.fixture
def day_record() -> ShiftRecord:
    return day(record(), record("inc-2-inherited-note"))


# Every section, always ------------------------------------------------------

HEADINGS = ("## 1 ", "## 2 ", "## 3 ", "## 4 ", "## 5 ", "## 6 ", "## 7 ", "## 8 ")


def test_every_section_renders(tmp_path: Path) -> None:
    """All eight, from written records, on any machine.

    This used to read `runs/milestones/`, which is gitignored — so on CI it
    skipped, and the one test that proves the whole document assembles was the
    one test CI never ran.
    """
    put(
        tmp_path,
        *(
            record(incident, arm=arm)
            for incident in ("inc-1-overrun", "inc-2-inherited-note", "inc-3-lost-answer")
            for arm in ("harness", "baseline")
        ),
    )
    out = report.report(tmp_path)
    for heading in HEADINGS:
        assert heading in out, heading
    assert "inc-3-lost-answer" in out


# Against the real records --------------------------------------------------


@pytest.mark.skipif(not M3.is_dir(), reason="the third milestone has not been run here")
def test_the_whole_report_renders_from_the_milestone_runs() -> None:
    """The same eight, over records a real shift wrote.

    Kept as well as the fabricated pass above, not instead of it: a generator
    tested only against hand-built records is tested against the shapes the
    test author thought of. This one catches a section that only works on a
    record nobody writes. It skips where the milestone was never run.
    """
    out = report.report(M3)
    for heading in HEADINGS:
        assert heading in out, heading
    assert "inc-3-lost-answer" in out


@pytest.mark.skipif(not M3.is_dir(), reason="the third milestone has not been run here")
def test_a_shifts_incidents_are_not_counted_twice() -> None:
    """A day carries its incidents inline and they are also on disk beside it.
    Loading both doubles every count in the spend table."""
    found = report.load(M3)
    seen = [(one.incident_id, one.arm) for one in found.incidents()]
    assert len(seen) == len(set(seen))


def test_a_directory_with_no_records_says_so() -> None:
    out = report.report(Path("runs") / "nothing-here")
    assert "Sem registos em" in out


def test_the_write_up_is_written_as_utf8_whatever_the_console_is(
    tmp_path: Path, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    """The deliverable is a file somebody redirects. `sys.stdout.write`
    encodes with the console codepage — not UTF-8 on Windows — which turned
    every middot, em dash and Portuguese accent in the headings into mojibake
    on the way to the file.

    Asserted on bytes that are actually non-ASCII. `Casos e resultados` was
    the old assertion and it is pure ASCII, so it survived any codepage — and
    with no records to read, the page it checked had no accent on it at all.
    """
    put(tmp_path, record(), record(arm="baseline"))
    assert report.main([str(tmp_path)]) == 0
    out = capsysbinary.readouterr().out
    assert out, "nothing was written"
    assert "## Síntese".encode() in out, "the heading did not survive as UTF-8"
    assert "## 1 · Entradas".encode() in out, "the middot did not survive as UTF-8"


def test_the_command_refuses_without_a_directory() -> None:
    """Printing an empty write-up for no arguments would look like a report
    about a day that went quietly."""
    assert report.main([]) == 2


# What it was allowed to spend, and what the two columns mean ----------------


def test_the_cost_table_names_the_ceiling_each_arm_ran_under() -> None:
    """Requests spent without the ceiling they were spent under cannot say
    whether an arm was cheap or was stopped at its wall."""
    out = report.spend(written(day(record(limit=60)), day(record(arm="baseline", limit=60))))
    rows = [line for line in out.splitlines() if line.startswith("| `")]
    assert rows, "no arm rows in the cost table"
    assert all("| 60 |" in row for row in rows), rows
    assert report._limit([record(limit=60)]) == "60"


def test_a_record_written_before_the_ceiling_was_kept_says_so() -> None:
    """Named, never derived from the arm: deriving it would print today's
    number against a run made under yesterday's."""
    assert report._limit([record()]) == report.UNAVAILABLE


def test_the_ceiling_column_does_not_collapse_two_different_ones() -> None:
    assert report._limit([record(limit=20), record(limit=60)]) == "20, 60"


def test_the_spend_note_gives_requests_and_tokens_for_both_arms() -> None:
    """The arm making fewer calls is not the cheaper one by default — cost is
    charged on tokens. Collapsing to one figure hides which way each went."""
    out = report._spend_shape(
        written(
            day(record(requests=17, tokens=10373, output=400)),
            day(record(arm="baseline", requests=12, tokens=12095, output=900), arm="baseline"),
        )
    )
    assert "`harness`: 17 pedidos, 10373 tokens de entrada, 400 de saída" in out
    assert "`baseline`: 12 pedidos, 12095 tokens de entrada, 900 de saída" in out
    assert "gasta menos" in out, "the question being answered is not stated"


def test_the_cost_table_reports_the_output_each_arm_generated() -> None:
    """Output is the dearer half at every provider, so a table without it
    cannot say what a run cost even when the tokens are all there."""
    out = report.spend(
        written(
            day(record(tokens=900, output=120)),
            day(record(arm="baseline", tokens=900, output=640)),
        )
    )
    assert "| tokens de saída |" in out
    assert report._output([record(output=120), record(output=640)]) == "760"


def test_an_output_count_nobody_recorded_is_named_and_not_summed_as_zero() -> None:
    """A run that failed before producing a result has no output count. Zero
    printed there reads as a run that generated nothing."""
    assert report._output([record(output=None)]) == report.UNAVAILABLE
    assert report._output([record(output=None), record(output=50)]) == "50"


def test_the_spend_note_leaves_out_an_output_nobody_recorded() -> None:
    """The table marks that figure unavailable. A note printing zero for the
    same runs would contradict it, and a reader who catches one disagreement
    stops trusting both."""
    out = report._spend_shape(
        written(
            day(record(requests=17, tokens=900, output=None)),
            day(record(arm="baseline", requests=12, tokens=800, output=None), arm="baseline"),
        )
    )
    assert "de saída" not in out
    assert "900 tokens de entrada" in out


def test_the_spend_note_says_nothing_about_arms_that_did_not_pair() -> None:
    """Two arms that worked different incidents have no shared figure, and a
    note comparing them anyway would read as a comparison."""
    assert report._spend_shape(written(day(record()))) == ""
    unpaired = written(
        day(record("inc-1-overrun", requests=17, tokens=900)),
        day(record("inc-2-inherited-note", arm="baseline", requests=12, tokens=800)),
    )
    assert report._spend_shape(unpaired) == ""


def test_the_cost_section_carries_the_spend_note() -> None:
    """Computed and then not printed is the same as not computed."""
    out = report.spend(
        written(
            day(record(requests=17, tokens=10373)),
            day(record(arm="baseline", requests=12, tokens=12095), arm="baseline"),
        )
    )
    assert "Pedidos e tokens não medem a mesma coisa" in out
    assert "17 pedidos" in out


# What the setup was, and what it ran under ----------------------------------


def case(directory: Path, incident_id: str, body: str) -> Path:
    """A case file where `_case` will find it."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{incident_id}.yaml"
    path.write_text(body, encoding="utf-8")
    return path


def test_the_inputs_table_reads_the_case_file_and_not_the_record(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Section 1 says what the incident was *set up* as, which no record
    carries. A seeded note and a withheld scope are what make the incident the
    incident, and neither shows in a trace until an agent trips over it — so a
    wrong key here prints `—` and reads like the case declared nothing.
    """
    monkeypatch.setattr(report, "CASES", tmp_path)
    case(
        tmp_path,
        "inc-1-overrun",
        "incident:\n"
        "  summary: a job overran into session hours\n"
        "faults:\n"
        "  - type: schedule\n"
        "memory_seed:\n"
        "  - memory_id: note-from-yesterday\n"
        "mcp:\n"
        "  credentials:\n"
        "    deployments:\n"
        "      scopes: [read]\n",
    )
    out = report.inputs(written(day(record())))

    assert "a job overran into session hours" in out
    assert "schedule" in out, "the fault kind came from `faults[].type`"
    assert "note-from-yesterday" in out, "the seeded note came from `memory_seed[].memory_id`"
    assert "`deployments`: read" in out, "the withheld scope came from `mcp.credentials`"
    assert report.UNAVAILABLE not in out


def test_an_incident_with_no_case_file_is_named_rather_than_guessed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`_case` returns None for a case that is not there. Rendered as a row of
    dashes it would read as a case that declared nothing, which is a different
    claim from one nobody can find."""
    monkeypatch.setattr(report, "CASES", tmp_path)
    assert report._case("inc-1-overrun") is None

    out = report.inputs(written(day(record())))
    assert report.UNAVAILABLE in out


def test_an_empty_case_file_is_not_a_missing_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`yaml.safe_load` returns None for an empty document. Passed on as None
    it would be indistinguishable from the file not existing."""
    monkeypatch.setattr(report, "CASES", tmp_path)
    case(tmp_path, "inc-1-overrun", "")
    assert report._case("inc-1-overrun") == {}


def test_provenance_names_the_version_the_commit_and_the_model_per_seat() -> None:
    """Section 5 is what makes a figure reproducible. Without the milestone and
    the commit the tables above are claims about no particular system."""
    out = report.provenance(written(day(record(version="m3-24x7"))))

    assert "m3-24x7" in out
    assert "`abc1234`" in out, "the commit stamp"
    assert "harness: `scripted`" in out, "the model, per seat"
    assert "| 3 |" in out, "the request budget the run was produced within"


def test_provenance_says_when_no_model_was_recorded() -> None:
    """A run with no model map is a run nobody can reproduce. An empty cell
    reads like a detail the table did not bother with."""
    one = record()
    one.models.clear()
    assert report.UNAVAILABLE in report.provenance(written(day(one)))


# The exported document ------------------------------------------------------


def test_the_document_is_self_contained() -> None:
    """Printed from a `file://` url. A stylesheet or a font fetched over the
    network renders differently on a machine with none — which is exactly the
    machine somebody exports on at the last minute."""
    from shift.evaluate import export

    source = "\n".join(["# Hello", "", "| a | b |", "| --- | --- |", "| 1 | 2 |"])
    page = export.document(source, "t")
    assert "<table>" in page, "tables are the write-up; the renderer must do them"
    for fetched in ("http://", "https://", "@import", "<link"):
        assert fetched not in page, fetched


def test_every_colour_in_the_document_comes_from_design_md() -> None:
    """`theme.color` refuses a name the file does not define, so the guard is
    that the stylesheet is built through it. This pins the other half: no hex
    typed in by hand."""
    import re

    from shift.evaluate import export
    from shift.ui import theme

    palette = {value.lower() for value in theme.tokens()["colors"].values()}
    used = {one.lower() for one in re.findall(r"#[0-9a-fA-F]{6}", export.stylesheet())}
    assert used, "a stylesheet with no colours is not reading the tokens"
    assert used <= palette, used - palette


def test_the_page_declares_no_background_of_its_own() -> None:
    """`@page` carries a margin, so a body colour paints a tinted rectangle
    inset in white with the text running near its edge. Paper stays paper; the
    palette arrives in the ink, which is the file's own darkest value."""
    from shift.evaluate import export
    from shift.ui import theme

    sheet = export.stylesheet()
    body = sheet.split("body {", 1)[1].split("}", 1)[0]
    assert "background:" not in body, body
    assert f"color: {theme.color('surface')}" in body


def test_a_table_header_repeats_across_a_page_break() -> None:
    """A verdict table split across pages loses its header, and a header-less
    column of `pass` says nothing about what passed."""
    from shift.evaluate import export

    assert "thead { display: table-header-group; }" in export.stylesheet()


def test_the_command_refuses_without_both_paths() -> None:
    from shift.evaluate import export

    assert export.main([]) == 2
    assert export.main(["only-one.md"]) == 2


def test_a_relative_destination_reaches_chrome_as_an_absolute_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Chrome does not resolve a relative `--print-to-pdf` against our working
    directory. Handed `docs/evaluation.pdf` it reports a path it cannot find
    and writes nothing — and `docs/` existing makes it look like anything but
    the path. Every other test here passes an absolute `tmp_path`, which is
    how the relative form went unexercised.
    """
    import subprocess

    from shift.evaluate import export

    seen: list[list[str]] = []

    def record(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        Path(argv[-2].removeprefix("--print-to-pdf=")).write_bytes(b"%PDF-")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(export, "chrome", lambda: "chrome")
    monkeypatch.setattr(subprocess, "run", record)
    monkeypatch.chdir(tmp_path)

    export.write_pdf("<html></html>", Path("docs") / "evaluation.pdf")
    printed = next(one for one in seen[0] if one.startswith("--print-to-pdf="))
    assert Path(printed.removeprefix("--print-to-pdf=")).is_absolute()


def test_reading_stdin_with_nothing_piped_in_fails_instead_of_blocking(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`-` means read the write-up from stdin. Run with nothing piped in,
    `read()` waits for an EOF a terminal never sends: no output, no timeout,
    for as long as anyone is willing to wait. It is the one path here with no
    clock on it, and it reads exactly like a slow export.
    """
    import sys

    from shift.evaluate import export

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    assert export.main(["-", str(tmp_path / "never.pdf")]) == 2
    assert not (tmp_path / "never.pdf").exists()


def test_chrome_on_path_wins_over_where_chrome_installs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """PATH first, because that is the one a reviewer can point at a specific
    build. The install locations are the fallback, not the default."""
    from shift.evaluate import export

    installed = tmp_path / "installed-chrome"
    installed.write_text("", encoding="utf-8")
    monkeypatch.setattr(export.shutil, "which", lambda name: "/on/path/chrome")
    monkeypatch.setattr(export, "CHROME", (str(installed),))

    assert export.chrome() == "/on/path/chrome"


def test_chrome_is_found_where_it_installs_when_it_is_not_on_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Chrome is on PATH on almost no Windows machine, which is the machine
    this is exported on. A listed path that does not exist is skipped rather
    than handed to `subprocess` as a command that will not run."""
    from shift.evaluate import export

    installed = tmp_path / "chrome.exe"
    installed.write_text("", encoding="utf-8")
    monkeypatch.setattr(export.shutil, "which", lambda name: None)
    monkeypatch.setattr(export, "CHROME", (str(tmp_path / "not-here.exe"), str(installed)))

    assert export.chrome() == str(installed)


def test_no_chrome_anywhere_leaves_the_html_and_says_where(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The path that matters most and is hardest to reach deliberately. With no
    browser the export cannot finish, so it must leave behind the one artifact
    that can still be printed by hand — and name it, rather than failing with
    the work discarded.
    """
    from shift.evaluate import export

    monkeypatch.setattr(export.shutil, "which", lambda name: None)
    monkeypatch.setattr(export, "CHROME", ())
    out = tmp_path / "evaluation.pdf"

    with pytest.raises(SystemExit) as raised:
        export.write_pdf("<html>the write-up</html>", out)

    page = out.with_suffix(".html")
    assert page.is_file(), "the HTML was discarded along with the failure"
    assert "the write-up" in page.read_text(encoding="utf-8")
    assert str(page) in str(raised.value), "the message does not say where it is"
    assert not out.exists()
