"""The write-up, rendered from records."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Iterator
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
    """Every record under the directories asked for."""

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
    """Read what is on disk, shift records first."""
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
    """The repeat each arm is judged on, keyed by incident, and the incidents both worked.

    The worst one, so an arm is credited with a property only where it held every
    time. Keying a record straight off `by_arm` let the last repeat read silently
    overwrite the first, which decided the preference by iteration order while the
    tally beside it counted every run.
    """
    harness = {one: _worst(repeats) for one, repeats in _repeats(found, HARNESS).items()}
    baseline = {one: _worst(repeats) for one, repeats in _repeats(found, BASELINE).items()}
    return harness, baseline, sorted(set(harness) & set(baseline))


def _repeats(found: Runs, arm: str) -> dict[str, list[IncidentRecord]]:
    """Every repeat of each incident on one arm, in the order the runs were read."""
    grouped: dict[str, list[IncidentRecord]] = {}
    for record in found.by_arm(arm):
        grouped.setdefault(record.incident_id, []).append(record)
    return grouped


def _worst(repeats: list[IncidentRecord]) -> IncidentRecord:
    return max(repeats, key=lambda record: (record.passed is not True, _failures(record)))


def _failures(record: IncidentRecord) -> int:
    return sum(1 for check in record.checks if check["verdict"] == "fail")


# Síntese --------------------------------------------------------------------


def summary(found: Runs) -> str:
    """Two paragraphs, and every number in them read from a record."""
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
            "custo, latência — e para no primeiro critério que as separe. Cada abordagem é "
            "julgada pela sua pior repetição, para que só conte o que se manteve em todas. "
            f"Aqui a preferida é a **{_preferred(verdict.preferred)}**, por {verdict.reason}. "
            "A preferência vale para estas "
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
                f"`{one}` — `harness` {_rate(_repeats(found, HARNESS)[one])}, "
                f"`baseline` {_rate(_repeats(found, BASELINE)[one])}"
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
    """Passes out of scored runs for one arm."""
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
    """The incidents where exactly one arm passed, named in both directions."""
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
    """What each incident was given, from the case files themselves."""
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
    """Every check, with what it wanted and what it got."""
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
    """The two arms, then the milestones. Both ragged where they have to be."""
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
        ours_all, theirs_all = _repeats(found, HARNESS), _repeats(found, BASELINE)
        for incident_id in shared:
            ours, theirs = ours_all[incident_id], theirs_all[incident_id]
            lines.append(
                f"| `{incident_id}` | {_every(ours, _verdict)} | {_every(theirs, _verdict)} "
                f"| {_every(ours, _requests)} / {_every(theirs, _requests)} "
                f"| {_every(ours, _seconds)} / {_every(theirs, _seconds)} |"
            )
        verdict = decide.compare(
            {
                HARNESS: [harness[one] for one in shared],
                BASELINE: [baseline[one] for one in shared],
            }
        )
        lines += ["", f"**Preferida:** {_preferred(verdict.preferred)} — {verdict.reason}", ""]

    lines += [
        "### Versões",
        "",
        "Os arquivos de marco correm com modelos programados, não pagos: passam por "
        "construção e dizem que o sistema daquele marco pontuava os casos que então "
        "existiam. Não são comparáveis com os resultados pagos acima.",
        "",
        _versions(),
    ]
    return "\n".join(lines).rstrip()


def _versions() -> str:
    """The milestone runs, on the cases that existed at each."""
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
    """The steps behind each claim, and the refusal behind each one stopped."""
    lines = [
        "## 4 · Rastos de execução",
        "",
        "O rasto completo de cada execução está no campo `trace` do seu registo, em "
        "`runs/<diretório>/<incidente>-<abordagem>.json`, que acompanha o repositório. "
        "Aqui fica o que o relatório sustentou com ele.",
        "",
    ]
    for record in sorted(found.incidents(), key=lambda one: (one.incident_id, one.arm)):
        cited = record.report.get("evidence") or []
        by_step = {call["step"]: call for call in record.trace}
        lines += [f"### `{record.incident_id}` · `{record.arm}`", ""]
        lines.append(_cause(record))
        lines.append("")
        lines.append(_cited(cited, by_step, record))
        missing = [step for step in cited if step not in by_step]
        if missing:
            lines.append("")
            lines.append(
                "**Citados mas ausentes do rasto:** "
                + ", ".join(str(step) for step in missing)
                + " — um passo que o relatório invoca e o rasto não tem."
            )
        lines += ["", _refusals(record), ""]
    return "\n".join(lines).rstrip()


def _cause(record: IncidentRecord) -> str:
    """The cause as the model wrote it, labelled as its words and not as a verdict."""
    written = record.report.get("root_cause")
    if not written:
        return "*Causa:* não estabelecida — o modelo não registou nenhuma."
    return f"*Causa, nas palavras do modelo:* {written}"


def _cited(cited: list[int], by_step: dict[int, Any], record: IncidentRecord) -> str:
    """Which steps carried the claim, and which tools they were, without the table."""
    if not cited:
        return f"*Evidência:* nenhum passo citado, de {len(record.trace)} no rasto."
    tools = dict.fromkeys(
        by_step[step]["tool"] for step in cited if step in by_step
    )  # ordered, deduplicated
    named = ", ".join(f"`{tool}`" for tool in list(tools)[:4])
    if len(tools) > 4:
        named += f" e mais {len(tools) - 4}"
    return (
        f"*Evidência:* {_count(len(cited), 'passo citado', 'passos citados')} "
        f"({', '.join(str(step) for step in cited)}) de {len(record.trace)} no rasto"
        + (f", em {named}." if named else ".")
    )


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
    """What every figure above was produced under."""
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
    """What each arm cost, and two different times."""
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
    """The request ceiling these runs were allowed, never derived from the arm."""
    seen = sorted(
        {record.usage["request_limit"] for record in records if "request_limit" in record.usage}
    )
    return ", ".join(str(one) for one in seen) if seen else UNAVAILABLE


def _output(records: list[IncidentRecord]) -> str:
    """Output tokens, or the gap where a run failed before reporting any."""
    known = [
        record.usage["output_tokens"]
        for record in records
        if record.usage.get("output_tokens") is not None
    ]
    return str(sum(known)) if known else UNAVAILABLE


def _spend_shape(found: Runs) -> str:
    """Why the two spend columns can point opposite ways, with the figures."""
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
    """Summed where every run has a price, and named where any does not."""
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

    A file beside a record is that run's own. The collector is never told which
    run is in flight, so it appends every run to one file above them, read
    filtered by run id; unfiltered it charges these runs with earlier ones.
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
    """What is ours, what went backwards, and what these numbers do not support."""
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
    """Nothing here was paid for."""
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
    """What the runs showed, drawn from sections 2 and 4 and nothing else."""
    lines = ["## 8 · Achados", ""]
    stopped = [(record, one) for record in found.incidents() for one in record.refusals]
    declared = [
        (record.incident_id, record.arm, gap)
        for record in found.incidents()
        for gap in record.report.get("gaps", [])
    ]
    failures = [record for record in found.incidents() if record.passed is False]
    worked = list(found.incidents())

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
        f"**Lacunas declaradas.** {len(declared)} em {_count(len(worked), 'execução', 'execuções')}"
        + (
            f", {len(declared) / len(worked):.1f} por execução. Uma lacuna é algo que a execução "
            "registou não ter conseguido estabelecer, dito no relatório em vez de omitido."
            if declared and worked
            else ". Nenhuma foi declarada."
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
    """An incident that failed after an earlier one did, in the same day."""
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
        "O texto escrito pelos próprios agentes — causas, lacunas e relatórios — aparece em "
        "inglês, porque o mundo simulado o é: alertas, runbooks e descrições de alterações "
        "chegam-lhes assim. Traduzi-lo aqui seria reescrever a evidência, e por isso vai como "
        "ficou registado.",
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
    return "passou" if record.passed else f"falhou ({_failures(record)})"


def _every(repeats: list[IncidentRecord], render: Callable[[IncidentRecord], str]) -> str:
    """Each repeat, so a divergence between them is read rather than averaged away."""
    return ", ".join(render(record) for record in repeats)


def _rate(repeats: list[IncidentRecord]) -> str:
    """How often this arm passed, for prose where a run of verdicts does not read.

    One run has no rate, and `1 de 1` says less than the verdict it replaces.
    """
    if len(repeats) == 1:
        return _verdict(repeats[0])
    return f"{sum(1 for record in repeats if record.passed)} de {len(repeats)}"


def _requests(record: IncidentRecord) -> str:
    return str(record.usage.get("requests", UNAVAILABLE))


def _seconds(record: IncidentRecord) -> str:
    return f"{record.latency.get('agent_s', 0.0):.2f}s"


def _count(number: int, singular: str, plural: str) -> str:
    """`1 execução`, `3 execuções`."""
    return f"{number} {singular if number == 1 else plural}"


def _preferred(verdict: str) -> str:
    """The verdict as a reader meets it."""
    return "nenhuma (empate)" if verdict == decide.TIE else f"`{verdict}`"


def _check(verdict: str) -> str:
    """The per-check verdict as the table shows it."""
    return {"pass": "passou", "fail": "falhou"}.get(verdict, verdict)


def _upper(value: str) -> str:
    """First letter only. `str.capitalize` lowercases everything after it, and
    the tallies carry arm names."""
    return value[:1].upper() + value[1:]


def _short(value: str, width: int) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= width else text[: width - 1] + "…"


def main(argv: list[str] | None = None) -> int:
    """Write the report as UTF-8 bytes, whatever the console is set to."""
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
