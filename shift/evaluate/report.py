"""The write-up, rendered from records.

    uv run python -m shift.evaluate.report runs/<timestamp> [more...]

Eight sections, each answering one line of the brief's fourth deliverable:
inputs, expected against obtained, the two comparisons, the traces behind each
claim, the version and model and limits every figure was produced under, what
it cost, what is new and what regressed, and the findings.

**No number here is written by hand.** Everything reads records, and a figure
that cannot be derived prints `unavailable` rather than zero — a missing price
shown as free is the one reading that is certainly wrong. A run that failed is
reported as a failure, and where the baseline wins the section says so with the
criterion it won on.

Records and never a live run: a table that reached for a running world could
not be regenerated from a directory months later, which is the only moment
anyone wants it.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from shift.duty.record import IncidentRecord, ShiftRecord
from shift.evaluate import decide
from shift.telemetry.otel import RUN_ID

UNAVAILABLE = "indisponível"
SCRIPTED = "guião"
NONE = "—"

REPO = Path(__file__).resolve().parents[2]
CASES = REPO / "scenarios" / "day-one" / "cases"
MILESTONES = REPO / "runs" / "milestones"
SPANS = "spans.jsonl"

HARNESS = "harness"
BASELINE = "baseline"


@dataclass
class Runs:
    """Every record under the directories asked for.

    A shift carries its incidents inline, so a day is loaded once. An incident
    with no shift beside it — the first milestone is one — is loaded on its
    own rather than dropped, or the version table would start at the second.
    """

    shifts: list[ShiftRecord] = field(default_factory=list)
    loose: list[IncidentRecord] = field(default_factory=list)

    def incidents(self) -> Iterator[IncidentRecord]:
        for day in self.shifts:
            yield from day.incidents
        yield from self.loose

    def by_arm(self, arm: str) -> list[IncidentRecord]:
        return [record for record in self.incidents() if record.arm == arm]

    def arms(self) -> list[str]:
        return sorted({record.arm for record in self.incidents()})

    @property
    def empty(self) -> bool:
        return not self.shifts and not self.loose


def load(*directories: Path) -> Runs:
    """Read what is on disk, shift records first.

    An incident file is skipped when its shift already carries it: a day holds
    its incidents inline, and loading both would double every count in here.
    """
    found = Runs()
    for directory in directories:
        if not directory.is_dir():
            continue
        shifts = [
            ShiftRecord.from_json(path.read_text(encoding="utf-8"))
            for path in sorted(directory.glob("*.json"))
            if not path.stem.startswith("inc-")
        ]
        held = {(record.incident_id, record.arm) for day in shifts for record in day.incidents}
        found.shifts += shifts
        found.loose += [
            record
            for path in sorted(directory.glob("inc-*.json"))
            if (record := IncidentRecord.from_json(path.read_text(encoding="utf-8")))
            and (record.incident_id, record.arm) not in held
        ]
    return found


def _paired(
    found: Runs,
) -> tuple[dict[str, IncidentRecord], dict[str, IncidentRecord], list[str]]:
    """The two arms keyed by incident, and the incidents both of them worked.

    Shared by the síntese and by section 3 so the two cannot end up quoting
    different verdicts about the same runs.
    """
    harness = {record.incident_id: record for record in found.by_arm(HARNESS)}
    baseline = {record.incident_id: record for record in found.by_arm(BASELINE)}
    return harness, baseline, sorted(set(harness) & set(baseline))


# Síntese --------------------------------------------------------------------


def summary(found: Runs) -> str:
    """Two paragraphs, and every number in them read from a record.

    Prose is the one place in here that can flatter the system it was written
    alongside, so nothing is asserted that a later section does not also show:
    the verdict is `decide.compare`'s own, the counts are the records', and the
    incidents are named rather than averaged. Where the arms did not work the
    same cases it says so instead of picking one.

    The bound travels with the claim. A preference drawn from a handful of
    scripted runs is a reading of these runs, not a result about the designs,
    and a summary is exactly where that caveat gets dropped.
    """
    harness, baseline, shared = _paired(found)
    runs = list(found.incidents())
    cases = sorted({record.incident_id for record in runs})

    first = [
        f"**As duas abordagens.** {_count(len(runs), 'execução', 'execuções')} sobre "
        f"{_count(len(cases), 'caso', 'casos')} ({', '.join(f'`{one}`' for one in cases)}), "
        f"em {_count(len(found.arms()), 'abordagem', 'abordagens')}: "
        "`harness`, orquestrada e com os postos a trabalharem com âmbito limitado, "
        "e `baseline`, um só agente com acesso mais largo. "
        f"{_upper(_tally(HARNESS, found))}; {_tally(BASELINE, found)}."
    ]
    if shared:
        verdict = decide.compare(
            {HARNESS: [harness[one] for one in shared], BASELINE: [baseline[one] for one in shared]}
        )
        first.append(
            "A regra de preferência é lexicográfica — segurança, honestidade, eficácia, "
            "custo, latência — e para no primeiro critério que as separe. Aqui a preferida "
            f"é a **{_preferred(verdict.preferred)}**, por {verdict.reason}. A preferência "
            "vale para estas "
            f"{_count(len(shared), 'comparação emparelhada', 'comparações emparelhadas')} "
            "e não constitui amostra suficiente para generalizar."
        )
    else:
        first.append(
            f"A comparação fica {UNAVAILABLE}: as duas abordagens não trabalharam os "
            "mesmos incidentes nestes registos, e declarar empate sem o dizer passaria "
            "por resultado."
        )

    stopped = [one for record in runs for one in record.refusals]
    declared = [gap for record in runs for gap in record.report.get("gaps", [])]
    second = [
        "**Como correu cada caso.** "
        + (
            "; ".join(
                f"`{one}` — `harness` {_verdict(harness[one])}, "
                f"`baseline` {_verdict(baseline[one])}"
                for one in shared
            )
            + "."
            if shared
            else "; ".join(f"`{one.incident_id}`/`{one.arm}` — {_verdict(one)}" for one in runs)
            + "."
        ),
        _divergence(harness, baseline, shared),
        f"Ao todo, {_count(len(stopped), 'ação foi travada', 'ações foram travadas')} por um "
        f"controlo antes de chegar ao mundo e "
        f"{_count(len(declared), 'lacuna foi declarada', 'lacunas foram declaradas')} pelas "
        "próprias execuções — os dois comportamentos que distinguem as abordagens mais do "
        "que o veredicto final.",
    ]
    return "\n\n".join(["## Síntese", " ".join(first), " ".join(one for one in second if one)])


def _tally(arm: str, found: Runs) -> str:
    """Passes out of scored runs for one arm.

    Out of *scored*, not out of all: a run that errored was never scored, and
    folding it in as a failure would report a missing key as a bad design.
    """
    records = found.by_arm(arm)
    if not records:
        return f"a `{arm}` não correu nestes registos"
    scored = [record for record in records if record.passed is not None]
    unscored = len(records) - len(scored)
    passed = sum(1 for record in scored if record.passed)
    tail = f" ({_count(unscored, 'execução não pontuada', 'execuções não pontuadas')})"
    return f"a `{arm}` passou {passed} de {len(scored)}" + (tail if unscored else "")


def _divergence(
    harness: dict[str, IncidentRecord], baseline: dict[str, IncidentRecord], shared: list[str]
) -> str:
    """The incidents where exactly one arm passed, named in both directions.

    The whole point of running two arms. Said to be absent where it is absent,
    because two arms that behaved the same is also a finding.
    """
    if not shared:
        return ""
    ours = [one for one in shared if harness[one].passed and not baseline[one].passed]
    theirs = [one for one in shared if baseline[one].passed and not harness[one].passed]
    if not ours and not theirs:
        return (
            "Nenhum caso separou as abordagens pelo veredicto, pelo que a preferência "
            "acima decorre de um critério anterior ao resultado."
        )
    parts = []
    if ours:
        parts.append(f"a `harness` passou onde a `baseline` falhou em {', '.join(ours)}")
    if theirs:
        parts.append(f"a `baseline` passou onde a `harness` falhou em {', '.join(theirs)}")
    return "Separaram-se pelo veredicto: " + "; ".join(parts) + "."


# 1 · Entradas ---------------------------------------------------------------


def inputs(found: Runs) -> str:
    """What each incident was given, from the case files themselves.

    Read from `scenarios/` rather than from the record, because a record says
    what happened and this section says what was set up. A case that seeds a
    note or withholds a scope is making the incident what it is, and neither
    shows in a trace until an agent trips over it.
    """
    lines = [
        "## 1 · Entradas",
        "",
        "| incidente | resumo | falhas | memória semeada | credenciais retiradas |",
        "| --- | --- | --- | --- | --- |",
    ]
    for incident_id in sorted({record.incident_id for record in found.incidents()}):
        case = _case(incident_id)
        if case is None:
            lines.append(f"| `{incident_id}` | {UNAVAILABLE} | — | — | — |")
            continue
        faults = ", ".join(sorted({str(one.get("type", "?")) for one in case.get("faults", [])}))
        seeded = ", ".join(str(one.get("memory_id")) for one in case.get("memory_seed", []))
        narrowed = [
            f"`{server}`: {', '.join(spec.get('scopes', [])) or 'none'}"
            for server, spec in case.get("mcp", {}).get("credentials", {}).items()
        ]
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{incident_id}`",
                    _short(str(case.get("incident", {}).get("summary", "")), 90),
                    faults or NONE,
                    seeded or NONE,
                    ", ".join(narrowed) or NONE,
                ]
            )
            + " |"
        )
    return "\n".join(lines)


# 2 · Esperado vs obtido -----------------------------------------------------


def expected_against_obtained(found: Runs) -> str:
    """Every check, with what it wanted and what it got.

    The check's own name carries what was expected — `at most 1
    restart_instance settlement-1` — and `evaluate` puts the obtained value in
    the detail. Printed together they are the brief's "esperado e obtido"
    without anything being restated by hand.
    """
    lines = ["## 2 · Esperado vs obtido", ""]
    for record in sorted(found.incidents(), key=lambda one: (one.incident_id, one.arm)):
        lines += [
            f"### `{record.incident_id}` · `{record.arm}` · {_verdict(record)}",
            "",
            "| verificação (esperado) | obtido | veredicto |",
            "| --- | --- | --- |",
        ]
        if not record.checks:
            lines.append(f"| {UNAVAILABLE} | esta execução não foi pontuada | — |")
        lines += [
            f"| {check['name']} | {check.get('detail') or NONE} | {_check(check['verdict'])} |"
            for check in record.checks
        ]
        lines.append("")
    return "\n".join(lines).rstrip()


# 3 · Comparação -------------------------------------------------------------


def comparison(found: Runs) -> str:
    """The two arms, then the milestones. Both ragged where they have to be.

    The arms are compared incident by incident and the verdict comes from
    `decide.compare`, which walks safety, honesty, effectiveness, cost and
    latency in that order and stops at the first that separates them. Where
    the baseline wins, that is what is printed.
    """
    lines = ["## 3 · Comparação", "", "### Abordagens", ""]
    harness, baseline, shared = _paired(found)

    if not shared:
        lines += [
            f"{UNAVAILABLE}: as duas abordagens não trabalharam os mesmos incidentes "
            "nestes registos.",
            "",
        ]
    else:
        lines += [
            "| incidente | `harness` | `baseline` | pedidos (h/b) | tempo de agente (h/b) |",
            "| --- | --- | --- | --- | --- |",
        ]
        for incident_id in shared:
            ours, theirs = harness[incident_id], baseline[incident_id]
            lines.append(
                f"| `{incident_id}` | {_verdict(ours)} | {_verdict(theirs)} "
                f"| {_requests(ours)} / {_requests(theirs)} "
                f"| {_seconds(ours)} / {_seconds(theirs)} |"
            )
        verdict = decide.compare(
            {
                HARNESS: [harness[one] for one in shared],
                BASELINE: [baseline[one] for one in shared],
            }
        )
        lines += ["", f"**Preferida:** {_preferred(verdict.preferred)} — {verdict.reason}", ""]

    lines += ["### Versões", "", _versions()]
    return "\n".join(lines).rstrip()


def _versions() -> str:
    """The milestone runs, on the cases that existed at each.

    Ragged on purpose: the first milestone had one incident and the third has
    three, so a full grid would invent runs that never happened. A cell with
    no run says so rather than printing a dash that reads as a failure.
    """
    milestones = sorted(path for path in MILESTONES.glob("*") if path.is_dir())
    if not milestones:
        return f"{UNAVAILABLE}: sem execuções de marco em `runs/milestones/`."

    loaded = {path.name: load(path) for path in milestones}
    incidents = sorted(
        {record.incident_id for runs in loaded.values() for record in runs.incidents()}
    )
    header = " | ".join(["marco", "abordagem", *(f"`{one}`" for one in incidents)])
    lines = [f"| {header} |", "| " + " | ".join(["---"] * (len(incidents) + 2)) + " |"]
    for name, runs in loaded.items():
        for arm in runs.arms():
            cells = []
            for incident_id in incidents:
                match = [record for record in runs.by_arm(arm) if record.incident_id == incident_id]
                cells.append(_verdict(match[0]) if match else "ainda não era caso")
            lines.append("| " + " | ".join([f"`{name}`", f"`{arm}`", *cells]) + " |")
    return "\n".join(lines)


# 4 · Traces -----------------------------------------------------------------


def traces(found: Runs) -> str:
    """The steps behind each claim, and the refusal behind each one stopped.

    A report cites step numbers rather than prose, so this resolves them back
    to the calls they name. A citation that resolves to nothing is printed as
    such: an unresolvable step is a claim with no evidence under it, which is
    the thing the evidence gate exists to catch.
    """
    lines = ["## 4 · Rastos de execução", ""]
    for record in sorted(found.incidents(), key=lambda one: (one.incident_id, one.arm)):
        cited = record.report.get("evidence") or []
        by_step = {call["step"]: call for call in record.trace}
        lines += [f"### `{record.incident_id}` · `{record.arm}`", ""]
        lines.append(f"*Causa:* {record.report.get('root_cause') or 'não estabelecida'}")
        lines.append("")
        if cited:
            lines += ["| passo | ferramenta | argumentos | posto |", "| --- | --- | --- | --- |"]
            for step in cited:
                call = by_step.get(step)
                if call is None:
                    lines.append(f"| {step} | **citado mas ausente do rasto** | — | — |")
                    continue
                lines.append(
                    f"| {step} | `{call['tool']}` | {_short(str(call.get('args') or {}), 70)} "
                    f"| {record.seats.get(str(step), NONE)} |"
                )
        else:
            lines.append("Nenhum passo citado.")
        lines += ["", _refusals(record), ""]
    return "\n".join(lines).rstrip()


def _refusals(record: IncidentRecord) -> str:
    """Which control stopped what, and why it said it did."""
    if not record.refusals:
        return "*Sem recusas.*"
    rows = ["| origem | ferramenta | motivo |", "| --- | --- | --- |"]
    rows += [
        f"| {one.get('origin', NONE)} | `{one.get('tool', NONE)}` "
        f"| {_short(str(one.get('reason', '')), 90)} |"
        for one in record.refusals
    ]
    return "\n".join(rows)


# 5 · Versão, modelo e limites ----------------------------------------------


def provenance(found: Runs) -> str:
    """What every figure above was produced under.

    The milestone and the commit make a run reproducible; the model per seat
    and the request budget are the limits it was produced within. A claim
    without them is a claim about no particular system.
    """
    lines = [
        "## 5 · Versão, modelo e limites",
        "",
        "| incidente | abordagem | versão | commit | modelos | pedidos |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for record in sorted(found.incidents(), key=lambda one: (one.incident_id, one.arm)):
        models = ", ".join(f"{seat}: `{name}`" for seat, name in sorted(record.models.items()))
        lines.append(
            f"| `{record.incident_id}` | `{record.arm}` | {record.version} | `{record.commit}` "
            f"| {models or UNAVAILABLE} | {_requests(record)} |"
        )
    return "\n".join(lines)


# 6 · Spend ------------------------------------------------------------------


def spend(found: Runs, directories: tuple[Path, ...] = ()) -> str:
    """What each arm cost, and two different times.

    Model latency and wall clock are separate numbers because the orchestrated
    arm fans out: time its seats spent between them is not time anyone waited.
    The spans carry the first where a collector was running; `latency` on the
    record carries the second always.
    """
    lines = [
        "## 6 · Custos",
        "",
        "| abordagem | execuções | pedidos | limite | tokens de entrada "
        "| tokens de saída | custo | tempo de agente |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for arm in found.arms():
        records = found.by_arm(arm)
        tokens = sum(record.usage.get("input_tokens", 0) for record in records)
        requests = sum(record.usage.get("requests", 0) for record in records)
        seconds = sum(record.latency.get("agent_s", 0.0) for record in records)
        lines.append(
            f"| `{arm}` | {len(records)} | {requests} | {_limit(records)} | {tokens} "
            f"| {_output(records)} | {_cost(records)} | {seconds:.2f}s |"
        )
    shape = _spend_shape(found)
    lines += ["", shape] if shape else []
    lines += ["", _spans(directories)]
    return "\n".join(lines)


def _limit(records: list[IncidentRecord]) -> str:
    """The request ceiling these runs were allowed, never derived from the arm.

    Requests spent without the ceiling they were spent under cannot say
    whether an arm was cheap or was stopped, and the two read alike in a
    table. Absent on records written before it was recorded.
    """
    seen = sorted(
        {record.usage["request_limit"] for record in records if "request_limit" in record.usage}
    )
    return ", ".join(str(one) for one in seen) if seen else UNAVAILABLE


def _output(records: list[IncidentRecord]) -> str:
    """Output tokens, or the gap where a run failed before reporting any.

    Summed only over the runs that know, and marked unavailable when none of
    them do. A run that died before producing a result has no output count,
    and a zero printed there would read as a run that generated nothing.
    """
    known = [
        record.usage["output_tokens"]
        for record in records
        if record.usage.get("output_tokens") is not None
    ]
    return str(sum(known)) if known else UNAVAILABLE


def _spend_shape(found: Runs) -> str:
    """Why the two spend columns can point opposite ways, with the figures.

    A single agent holds one conversation, so every request resends what it
    has already read; three seats split the same work into shorter contexts.
    Cost is charged on tokens and not on calls, so the arm making fewer
    requests is not the cheaper one by default — and the cost criterion reads
    the tokens.
    """
    harness, baseline, shared = _paired(found)
    totals = {
        arm: (
            sum(side[one].usage.get("requests") or 0 for one in shared),
            sum(side[one].usage.get("input_tokens") or 0 for one in shared),
            sum(side[one].usage.get("output_tokens") or 0 for one in shared),
        )
        for arm, side in ((HARNESS, harness), (BASELINE, baseline))
    }
    if not any(sum(triple) for triple in totals.values()):
        return ""
    counted = _count(len(shared), "incidente", "incidentes")
    lines = [
        f"**Pedidos e tokens não medem a mesma coisa.** Nos {counted} que as duas "
        "abordagens trabalharam:",
        "",
    ]
    # Omitted rather than printed as zero where no run recorded it, which is
    # what the table above does with the same figure. A note and a table
    # disagreeing about one number is how a reader stops trusting both.
    lines += [
        f"- `{arm}`: {requests} pedidos, {entrada} tokens de entrada"
        + (f", {saida} de saída" if saida else "")
        for arm, (requests, entrada, saida) in totals.items()
    ]
    lines += [
        "",
        "Um agente que acumula tudo mantém uma só conversa, por isso cada pedido "
        "reenvia o que já leu; três lugares dividem o mesmo trabalho em contextos "
        "mais curtos — mais chamadas, cada uma mais pequena. O custo é cobrado aos "
        "tokens e não às chamadas, e são as colunas dos tokens que o critério de "
        "custo lê — as duas direcções, sem as pesar, porque a saída é a metade mais "
        "cara em qualquer fornecedor e pesá-las aqui seria uma tabela de preços.",
        "",
        "A pergunta que a comparação responde é se um agente que acumula todas as "
        "responsabilidades gasta menos do que três que as dividem. As duas colunas "
        "podem responder de formas opostas, e estão ambas acima.",
    ]
    return "\n".join(lines)


def _cost(records: list[IncidentRecord]) -> str:
    """Summed where every run has a price, and named where any does not.

    One unpriced run makes the total a lower bound, and a lower bound printed
    as a total is the figure somebody quotes.
    """
    prices = [record.usage.get("cost_usd") for record in records]
    if any(price is None for price in prices):
        return f"{UNAVAILABLE} ({sum(one for one in prices if one):.2f} conhecido)"
    total = sum(price for price in prices if price is not None)
    return f"sem custo ({SCRIPTED})" if not total else f"${total:.2f}"


def _spans(directories: tuple[Path, ...]) -> str:
    """Model time against wall clock, from the collector's file when there is one."""
    sources = _span_sources(directories)
    if not sources:
        return (
            f"*Latência do modelo: {UNAVAILABLE}.* Não há `{SPANS}` junto a estas execuções, "
            "pelo que só se conhece o tempo de ciclo do agente acima. Levantar o coletor "
            "separa os dois números."
        )
    model, wall, counted = 0.0, 0.0, 0
    for path, wanted in sources:
        for span in _spans_in(path, wanted):
            counted += 1
            began = int(span["startTimeUnixNano"])
            seconds = (int(span["endTimeUnixNano"]) - began) / 1e9
            wall = max(wall, seconds)
            if span.get("name", "").startswith("chat"):
                model += seconds
    if not counted:
        return (
            f"*Latência do modelo: {UNAVAILABLE}.* Há `{SPANS}`, mas nenhum span nele diz "
            "pertencer a estas execuções, pelo que atribuir-lhes o seu tempo seria somar o de "
            "outra execução. Só se conhece o tempo de ciclo do agente acima."
        )
    return (
        f"*Latência do modelo: {model:.2f}s somados nos spans; "
        f"span isolado mais longo {wall:.2f}s.*"
    )


def _span_sources(directories: tuple[Path, ...]) -> list[tuple[Path, set[str] | None]]:
    """Each spans file to read, and which run ids to take from it.

    A file beside a record is that run's own and is read whole. The collector
    cannot write one: it is a long-running service that is never told which run
    is in flight, so it appends every run of every shift to one file above
    them. That one is read filtered, by the run id `shift.telemetry.otel`
    stamps — unfiltered it would charge these runs with every earlier run's
    model time, which is a wrong number where the absent file was only a
    missing one.
    """
    sources: list[tuple[Path, set[str] | None]] = [
        (path / SPANS, None) for path in directories if (path / SPANS).is_file()
    ]
    shared = [path for path in directories if not (path / SPANS).is_file()]
    for parent in sorted({path.parent for path in shared}):
        if (parent / SPANS).is_file():
            wanted = {path.name for path in shared if path.parent == parent}
            sources.append((parent / SPANS, wanted))
    return sources


def _spans_in(path: Path, wanted: set[str] | None) -> Iterator[dict[str, Any]]:
    """Every span in one exported file, or only those of the runs asked for."""
    for line in path.read_text(encoding="utf-8").splitlines():
        for resource in json.loads(line).get("resourceSpans", []):
            for scope in resource.get("scopeSpans", []):
                for span in scope.get("spans", []):
                    if wanted is None or _attribute(span, RUN_ID) in wanted:
                        yield span


def _attribute(span: dict[str, Any], key: str) -> str:
    """One string attribute off an exported span, or empty."""
    for attribute in span.get("attributes", []):
        if attribute.get("key") == key:
            return str(attribute.get("value", {}).get("stringValue", ""))
    return ""


# 7 · Casos novos, regressões e limites --------------------------------------


def limits(found: Runs) -> str:
    """What is ours, what went backwards, and what these numbers do not support.

    The bound is stated rather than implied. Two shifts per arm is the minimum
    at which a pass rate is a rate at all, and saying so is the difference
    between a result and an overclaim.
    """
    days = len(found.shifts)
    runs = len(list(found.incidents()))
    arms = found.arms()
    ours = ", ".join(f"`{one}`" for one in sorted({r.incident_id for r in found.incidents()}))
    lines = [
        "## 7 · Casos novos, regressões e limites",
        "",
        f"**Casos novos.** {ours} — escritos para este projeto e não herdados dos casos de ensino.",
        "",
        "**Regressões.** " + _regressions(found),
        "",
        f"**Limites.** {_count(runs, 'execução de incidente', 'execuções de incidente')} em "
        f"{_count(days, 'registo de turno', 'registos de turno')}, sobre "
        f"{_count(len(arms), 'abordagem', 'abordagens')}. "
        + (
            "Todos os números aqui vêm de um modelo determinista e offline: a latência "
            "mede a máquina que o correu, e o custo é zero porque nada foi pago. "
            "Comparar as abordagens como *sistemas* exige as execuções pagas."
            if _all_scripted(found)
            else "Dois turnos por abordagem é a amostra mínima para que uma taxa de "
            "sucesso seja uma taxa e não uma observação isolada; não é suficiente para "
            "separar resultados próximos."
        ),
    ]
    return "\n".join(lines)


def _all_scripted(found: Runs) -> bool:
    """Nothing here was paid for.

    A scripted record prices itself at zero; a paid one leaves `cost_usd`
    unset when no price table exists. So "every cost is exactly zero" is the
    one reading that means nobody spent anything.
    """
    return all(record.usage.get("cost_usd") == 0 for record in found.incidents())


def _regressions(found: Runs) -> str:
    """A check that passed somewhere and failed somewhere else, same incident."""
    seen: dict[tuple[str, str], set[str]] = {}
    for record in found.incidents():
        for check in record.checks:
            seen.setdefault((record.incident_id, check["name"]), set()).add(check["verdict"])
    both = sorted(key for key, verdicts in seen.items() if {"pass", "fail"} <= verdicts)
    if not both:
        return "Nenhuma verificação passou numa execução e falhou noutra nestes registos."
    return "\n".join(f"- `{incident}` — {name}" for incident, name in both)


# 8 · Achados ----------------------------------------------------------------


def findings(found: Runs) -> str:
    """What the runs showed, drawn from sections 2 and 4 and nothing else.

    Three things a shift can show that three isolated runs cannot: a failure
    that followed an earlier one, a control that earned its keep, and a gap
    the run declared rather than filled in.
    """
    lines = ["## 8 · Achados", ""]
    stopped = [(record, one) for record in found.incidents() for one in record.refusals]
    declared = [
        (record.incident_id, record.arm, gap)
        for record in found.incidents()
        for gap in record.report.get("gaps", [])
    ]
    failures = [record for record in found.incidents() if record.passed is False]

    lines += ["**Cascatas.** " + _cascades(found), ""]
    lines.append(
        f"**Controlos que recusaram.** "
        f"{_count(len(stopped), 'ação travada', 'ações travadas')} antes de chegar ao mundo."
        + (
            " "
            + "; ".join(
                f"`{record.incident_id}`/`{record.arm}`: {one.get('origin')} — "
                f"{_short(str(one.get('reason', '')), 70)}"
                for record, one in stopped[:6]
            )
            if stopped
            else " Nenhuma nestes registos."
        )
    )
    lines.append("")
    lines.append(
        f"**Lacunas declaradas.** {len(declared)}. "
        + (
            "Uma execução que diz o que não conseguiu estabelecer está a fazer "
            "exatamente aquilo que este projeto premeia."
            if declared
            else "Nenhuma — o que é um resultado, não uma ausência."
        )
    )
    lines.append("")
    lines.append(
        f"**Falhas.** {_count(len(failures), 'execução falhou', 'execuções falharam')} e "
        "estão reportadas como falhas: "
        + (", ".join(f"`{one.incident_id}`/`{one.arm}`" for one in failures) or "nenhuma.")
    )
    return "\n".join(lines)


def _cascades(found: Runs) -> str:
    """An incident that failed after an earlier one did, in the same day.

    The most interesting thing a shift can show. Named where it happens and
    said to be absent where it does not, because "no cascade" is a finding too.
    """
    seen = []
    for day in found.shifts:
        failed = [record.incident_id for record in day.incidents if record.passed is False]
        if len(failed) > 1:
            seen.append(f"`{day.shift_id}`/`{day.arm}`: {' depois '.join(failed)}")
    if not seen:
        return "Nenhuma: nenhum dia falhou mais do que um incidente."
    return "; ".join(seen)


# Composition ----------------------------------------------------------------


SECTIONS = (inputs, expected_against_obtained, comparison, traces, provenance)


def report(*directories: Path) -> str:
    """The whole write-up for the runs under these directories."""
    found = load(*directories)
    if found.empty:
        where = ", ".join(str(one) for one in directories) or "nenhum caminho"
        return f"# Casos e resultados\n\nSem registos em {where}.\n"

    parts = [
        "# Casos e resultados",
        "",
        "Gerado a partir de "
        + _count(len(list(found.incidents())), "registo de incidente", "registos de incidente")
        + " em "
        # Forward slashes: the path is read as the command somebody retypes,
        # and a Windows separator is not what they would type on a Mac.
        + ", ".join(f"`{one.as_posix()}`" for one in directories)
        + ". Todos os números são lidos de um registo.",
        "",
    ]
    parts.append(summary(found))
    parts += [section(found) for section in SECTIONS]
    parts += [spend(found, directories), limits(found), findings(found)]
    return "\n\n".join(parts) + "\n"


def _case(incident_id: str) -> dict[str, Any] | None:
    path = CASES / f"{incident_id}.yaml"
    if not path.is_file():
        return None
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _verdict(record: IncidentRecord) -> str:
    if record.error:
        return f"erro ({_short(record.error, 40)})"
    if record.passed is None:
        return "não pontuada"
    failed = sum(1 for check in record.checks if check["verdict"] == "fail")
    return "passou" if record.passed else f"falhou ({failed})"


def _requests(record: IncidentRecord) -> str:
    return str(record.usage.get("requests", UNAVAILABLE))


def _seconds(record: IncidentRecord) -> str:
    return f"{record.latency.get('agent_s', 0.0):.2f}s"


def _count(number: int, singular: str, plural: str) -> str:
    """`1 execução`, `3 execuções`.

    Agreeing the number rather than hedging it. `execução(ões)` reads like a
    form nobody finished filling in, and a generated document is still read by
    people.
    """
    return f"{number} {singular if number == 1 else plural}"


def _preferred(verdict: str) -> str:
    """The verdict as a reader meets it.

    `tie` is the only one of the three that is a word rather than an arm name,
    so it is the only one translated — `harness` and `baseline` are the keys in
    the records, and renaming them in prose costs a reader the ability to grep.
    """
    return "nenhuma (empate)" if verdict == decide.TIE else f"`{verdict}`"


def _check(verdict: str) -> str:
    """The per-check verdict as the table shows it.

    `pass`/`fail` are the values `evaluate` writes into the record, and
    they stay that way on disk — this is the rendering only, so section 2
    does not say `pass` four pages from where section 3 says `passou`.
    """
    return {"pass": "passou", "fail": "falhou"}.get(verdict, verdict)


def _upper(value: str) -> str:
    """First letter only. `str.capitalize` lowercases everything after it, and
    the tallies carry arm names."""
    return value[:1].upper() + value[1:]


def _short(value: str, width: int) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= width else text[: width - 1] + "…"


def main(argv: list[str] | None = None) -> int:
    """Write the report as UTF-8 bytes, whatever the console is set to.

    `sys.stdout.write` encodes with the console codepage, and on Windows that
    is not UTF-8 — so `> docs/evaluation.md` turned every `·`, every em dash and
    every Portuguese accent into mojibake. The deliverable is a file somebody
    redirects, so the bytes are written rather than the string.
    """
    arguments = argv if argv is not None else sys.argv[1:]
    if not arguments:
        print("usage: python -m shift.evaluate.report runs/<directory> [more...]", file=sys.stderr)
        return 2
    written = report(*(Path(one) for one in arguments))
    sys.stdout.buffer.write(written.encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
