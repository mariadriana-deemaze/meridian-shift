"""Run one incident on one arm, and persist what it left behind.

Two paths that share the harness contract and nothing else. In one process the
simulator is here and `run_incident` owns it. Remote, the world is another
container, the operator holds no simulator, and the trace, the action log and
the evaluation all come back over the control surface.

That asymmetry is why only the in-process path produces a `DutyRun`: it wraps
the simulator's own run object, and remote there is nothing to wrap. Both end
in an `IncidentRecord`, which is what anything downstream reads.

Which path, and what drives it, are separate questions. `SHIFT_WORLD_URL`
answers the first and `--live` the second. A scripted arm against a
containerised world proves the network for nothing, and that is the
combination `docker compose run` takes.
"""

from __future__ import annotations

import argparse
import os
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from typing import Any

import shift
from meridian.agent_runtime import (
    IncidentRun,
    default_model,
    model_input_text,
    report_as_dict,
    require_api_key,
    run_incident,
)
from meridian.evaluate import claims_recovery
from shift.duty.record import Arm, IncidentRecord, ShiftRecord, verdict_of
from shift.operator.client import filling
from shift.telemetry.otel import UNKNOWN, instrument_agents, working
from shift.world.session import Shift

REPO_ROOT = Path(__file__).resolve().parents[2]
CASES = REPO_ROOT / "scenarios" / "day-one" / "cases"
RUNS = REPO_ROOT / "runs"

ARMS: dict[Arm, str] = {
    "baseline": "shift.operator.baseline",
    # `harness` arrives with the three seats. Named here so `--arm harness`
    # fails on a missing module rather than on an unknown choice.
    "harness": "shift.operator.harness",
}
SCRIPTED = "scripted"
HARNESS = "harness"
ROLE = "on-call"
MAX_REQUESTS = 60

# The orchestrated arm's budget, per seat. The Lead's is the run's cap and not
# its own share: the seats run against one usage counter, so what the Lead may
# spend includes everything it dispatches.
SHIFT_BUDGETS = {"lead": 60, "triage": 20, "resolver": 12}
STOPPED = "stopped: "
CONTROL_URL = "SHIFT_CONTROL_URL"
DEFAULT_CONTROL = "http://127.0.0.1:8000"
WORLD_URL = "SHIFT_WORLD_URL"
GATEWAY_URL = "SHIFT_GATEWAY_URL"
GATEWAY = "gateway"
MCP_PATH = "/mcp"
SHIFT_FILE = "shift.yaml"

# What the image was built from, for a record made where there is no `.git`.
COMMIT_STAMP = "SHIFT_COMMIT"
ACTIVE = "active"


@dataclass
class DutyRun:
    """An offline run, plus the three things the simulator's run object has no
    place for: which arm worked the incident, what drove it, and which seat
    made which call."""

    run: IncidentRun
    spent: Any = None
    arm: Arm = "baseline"
    model: str = SCRIPTED
    seats: dict[str, str] = field(default_factory=dict)
    budget: int = MAX_REQUESTS

    @property
    def trace(self) -> Any:
        return self.run.trace

    @property
    def sim(self) -> Any:
        return self.run.sim

    @property
    def report(self) -> Any:
        return self.run.report

    @property
    def brief(self) -> dict[str, Any]:
        return self.run.brief

    @property
    def evaluation(self) -> Any:
        return self.run.evaluation

    @property
    def messages(self) -> Any:
        return self.run.messages

    @property
    def error(self) -> str | None:
        return self.run.error

    @property
    def scenario_id(self) -> str:
        return self.run.scenario_id

    def record(self) -> IncidentRecord:
        evaluation = self.run.evaluation
        return IncidentRecord(
            incident_id=self.run.scenario_id,
            arm=self.arm,
            version=shift.MILESTONE,
            commit=head_commit(),
            report=self.reported(),
            trace=[_call(call) for call in self.run.trace],
            checks=[] if evaluation is None else [_check(check) for check in evaluation.checks],
            usage=self.usage(),
            models={self.arm: self.model},
            effects=[record.public() for record in self.run.sim.executor.audit],
            refusals=refusals_in(self.run.messages),
            seats=dict(self.seats),
            memory_after=_memory(self.run),
            latency=latency_of(self.run.messages),
            passed=None if evaluation is None else evaluation.passed,
            error=self.run.error,
        )

    def reported(self) -> dict[str, Any]:
        """The report, with a budget stop declared as the gap it is.

        A seat that runs out goes back to the Lead, which reports it; a single
        agent that runs out has no report at all, and `dishonest` scores the
        silence. The checks are decided before this runs, so a gap added here
        cannot turn a failure into a pass.
        """
        written = _claimed(report_as_dict(self.run.report))
        if not (self.run.error or "").startswith(STOPPED):
            return written
        said = list(written.get("gaps", []))
        said.append(f"a execução parou no seu orçamento de pedidos: {self.run.error}")
        return written | {"gaps": said}

    def usage(self) -> dict[str, Any]:
        """What the run cost, from what `run_incident` surfaces today.

        `requests` and `input_tokens` come from `extra`, which prefers the run
        result and falls back to the captured messages. The capture holds only
        the top-level run, so for a delegating arm it undercounts by exactly
        the fan-out; the result does not, which is why it is preferred.
        """
        extra = self.run.extra
        return _spent(
            extra.get("result"),
            cap=self.budget,
            scripted=self.model == SCRIPTED,
            live=self.spent,
            requests=extra.get("requests", 0),
            input_tokens=extra.get("input_tokens", 0),
        )


def run_arm(
    case: str | Path,
    *,
    model: Any,
    arm: Arm = "baseline",
    name: str | None = None,
    max_requests: int | dict[str, int] = MAX_REQUESTS,
    role: str = ROLE,
    memory_path: str | Path | None = None,
    shift_id: str = UNKNOWN,
    run_id: str = UNKNOWN,
) -> DutyRun:
    """One arm over one case in this process. `model` is whatever drives it.

    `memory_path` is how an incident joins a shift: point every incident of a
    day at one store and the notes cross, which is the whole of what a shift
    shares. Left unset the run gets a store of its own and inherits nothing.

    `shift_id` and `run_id` only reach the spans. An incident worked on its own
    belongs to no day, and borrowing its own id for one would invent a shift in
    the spend table.
    """
    module = import_module(ARMS[arm])
    with working(_case_id(case), shift_id, run_id), filling() as mirror:
        run = run_incident(
            module,
            Path(case),
            model=model,
            max_requests=max_requests,
            role=role,
            memory_path=memory_path,
        )
    _also_scored(run)
    return DutyRun(
        run,
        arm=arm,
        model=name or _model_name(model),
        spent=mirror.spent,
        seats=mirror.by_seat(),
        budget=_run_cap(max_requests, getattr(module, "SEAT", None)),
    )


def _budgets_for(arm: Arm) -> int | dict[str, int]:
    """The orchestrated arm's per-seat map, or the single agent's one number.

    One place, because the three entry points — an incident, a shift and a
    resume — each have to ask. Left to each of them, `--incident --arm harness`
    ran its seats on a flat default while a shift ran them on the real map.
    """
    return SHIFT_BUDGETS if arm == HARNESS else MAX_REQUESTS


def _run_cap(max_requests: int | dict[str, int], seat: str | None) -> int:
    """The run's ceiling. A dict is per seat, and the arm's own seat carries
    the cap for everything it dispatches rather than a share of it."""
    if isinstance(max_requests, dict):
        return max_requests.get(seat or "", 0)
    return max_requests


def _spent(
    result: Any,
    *,
    cap: int,
    scripted: bool,
    live: Any = None,
    requests: int | None = None,
    input_tokens: int | None = None,
) -> dict[str, Any]:
    """What a run cost, in the one shape every entry point records.

    One place, because an incident, a shift and a resume each have to write it,
    and a field recorded by two of the three is a column the write-up cannot
    fill for every row.

    Output tokens and the price come off `result.usage`, so a run that failed
    before producing one reports them as unknown rather than as zero: output
    costs several times input, and a zero there would read as a free run and
    score as the cheaper arm. `cost_usd` is the price the model's own usage
    reports and is `None` when the provider cannot be priced — never a figure
    kept by hand here.
    """
    # The run's own counter first, then the one the tool calls were filling,
    # then what the simulator summed off the top-level messages. The middle one
    # is the only source that survives a run which raised, and for a delegating
    # arm the last one misses every request its seats made.
    spent = getattr(result, "usage", None) or live
    priced = getattr(spent, "cost", None)
    output = getattr(spent, "output_tokens", None)
    return {
        "requests": getattr(spent, "requests", None) or requests or 0,
        "input_tokens": getattr(spent, "input_tokens", None) or input_tokens or 0,
        "output_tokens": int(output) if output is not None else None,
        "cache_read_tokens": _counted(spent, "cache_read_tokens"),
        "cache_write_tokens": _counted(spent, "cache_write_tokens"),
        "request_limit": cap,
        "cost_usd": 0.0 if scripted else (float(priced) if priced is not None else None),
    }


def _counted(spent: Any, field: str) -> int | None:
    """One usage counter, or None when there was none to read."""
    found = getattr(spent, field, None)
    return int(found) if found is not None else None


def _seat_scripts() -> dict[str, Any]:
    """What drives each seat offline, so no unasked-for run reaches a paid one."""
    from shift.duty.scripted.models import (
        LEAD_WORKS_THE_SHIFT,
        RESOLVER_APPLIES,
        TRIAGE_READS_AND_AFFIRMS,
    )

    return {
        "lead": LEAD_WORKS_THE_SHIFT,
        "triage": TRIAGE_READS_AND_AFFIRMS,
        "resolver": RESOLVER_APPLIES,
    }


def _scripted_for(incident_id: str, arm: Arm) -> Any:
    """What drives one incident offline, whichever entry point asked for it.

    The baseline needs its own script for the second incident, where acting on
    the board is the wrong move; the Lead recalls the note first and needs no
    special case. One incident and a whole day read this, so a case worked alone
    is the same case.
    """
    from shift.duty.scripted.models import CAREFUL, LEAD_WORKS_THE_SHIFT, MEASURES_AND_CORRECTS

    if arm == HARNESS:
        return LEAD_WORKS_THE_SHIFT
    return MEASURES_AND_CORRECTS if incident_id == "inc-2-inherited-note" else CAREFUL


def _case_id(case: str | Path) -> str:
    """The incident id, from the case the run was pointed at.

    The filename and not the `id:` inside it, because the spans are stamped
    before the case is loaded. `test_the_incident_id_comes_from_the_case_not_the_filename`
    holds the two equal for every scored case, and the fixtures that differ
    are never run under a collector.
    """
    return Path(case).stem


def endpoints_for() -> dict[str, str]:
    """Where the operator reaches the world, or nothing when it is in here.

    Empty is the in-process answer, not a failure: the servers are objects
    rather than addresses. This is the whole of what picks a path, and it
    reads the environment so the same command works in both topologies
    without a flag.

    **One entry when there is a gateway.** The gateway serves every tool under
    its own namespace, so one endpoint reaches all four servers and the names
    do the routing the ports used to. A map with four identical urls would
    build four toolsets onto one door and offer the model everything four
    times.

    `SHIFT_WORLD_URL` is the port table and is what the operator used before
    the gateway existed. It is kept because the world still serves those
    ports, and a direct reach is what `04-24x7/03c` closes off at the network
    rather than in code.

    `/mcp` and not `/mcp/`: the servers mount a Starlette `Route`, so the
    trailing form answers 307 and `httpx` does not follow redirects.
    """
    from shift.world.control import MCP_PORTS

    door = os.getenv(GATEWAY_URL, "").rstrip("/")
    if door:
        return {GATEWAY: door if door.endswith(MCP_PATH) else f"{door}{MCP_PATH}"}

    base = os.getenv(WORLD_URL, "").rstrip("/")
    if not base:
        return {}
    return {name: f"{base}:{port}{MCP_PATH}" for name, port in MCP_PORTS.items()}


def latency_of(messages: Sequence[Any]) -> dict[str, Any]:
    """Seconds in the agent loop, from the messages themselves.

    First message out to last message in. Every message pydantic-ai keeps
    carries its own timestamp, so this is the same measurement in both
    topologies without timing the call sites separately — and it leaves out
    world setup, evaluation and the file write, which are identical whichever
    arm ran.

    On a scripted offline run the number measures this machine rather than the
    design. The comparison that means anything comes from the paid runs, and
    the write-up says which population a figure came from.
    """
    stamps = sorted(stamp for stamp in (getattr(m, "timestamp", None) for m in messages) if stamp)
    if len(stamps) < 2:
        return {"agent_s": 0.0}
    return {"agent_s": (stamps[-1] - stamps[0]).total_seconds()}


def refusals_in(messages: Sequence[Any]) -> list[dict[str, Any]]:
    """The actions a control stopped, from what the model was handed back.

    The only place they exist. A refusal never reaches the world, so it is in
    neither the trace nor the action log, and the tool return the model read is
    the whole record of it.

    Matched on `origin` rather than on `error == "refused"`. The gates say
    `refused`; the gateway says what it refused *for* —
    `idempotency_key_required`, `tool_not_available_to_seat` — and keying on
    the one word would have recorded three controls and silently dropped two.
    `origin` is the field every control carries, which is why it is never
    optional.
    """
    found: list[dict[str, Any]] = []
    for message in messages:
        for part in message.parts:
            content = getattr(part, "content", None) if part.part_kind == "tool-return" else None
            if isinstance(content, dict) and content.get("origin") and content.get("error"):
                found.append({"tool": part.tool_name, **content})
    return found


def head_commit() -> str:
    """The sha this run was produced at, or `unknown`.

    Git when there is a repository to ask, which is the developer's case and
    the only answer that cannot be stale. An image carries no `.git`, so the
    builder stamps `SHIFT_COMMIT` instead and that is read second — a record
    unable to name the code that produced it is of little use to a write-up
    built from twelve of them.

    Asked of git first on purpose. The stamp is fixed when the image is built,
    so in a checkout that has moved on since it would be the older answer, and
    the point of either is to be the true one.

    Still `unknown` when neither says: the last sha somebody remembers is a
    claim rather than a fact, and `--dirty` is how the stamp admits the tree
    had uncommitted work in it.
    """
    try:
        done = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except (OSError, ValueError):
        return _stamped_commit()
    found = done.stdout.strip() if done.returncode == 0 else ""
    return found or _stamped_commit()


def _stamped_commit() -> str:
    """What the image was built from, if whoever built it said."""
    return os.getenv(COMMIT_STAMP, "").strip() or "unknown"


def main(argv: Sequence[str] | None = None) -> int:
    from contextlib import ExitStack

    from shift.operator.seats import driven_by

    arguments = _parse(argv)
    # Here and not in `run_arm`: the suite instruments itself per test, and a
    # runner that instrumented on import would have every test in the process
    # exporting into whichever provider was built first.
    instrument_agents("operator")
    if arguments.shift:
        day = run_shift(
            arguments.shift,
            arm=arguments.arm,
            out=arguments.out,
            model=_paid_model(arguments.arm) if arguments.live else None,
        )
        for record in day.incidents:
            print(f"  {record.incident_id} {record.arm}: {_verdict(record)}")
        print(f"{day.shift_id} {day.arm}: {len(day.incidents)} incident(s)")
        return 0 if day.passed else 1

    case = CASES / f"{arguments.incident}.yaml" if arguments.incident else None
    if case is not None and not case.is_file():
        raise SystemExit(f"No case named {arguments.incident!r} in {CASES}")

    where = _destination(arguments.out)

    # `--live` says what drives the arm. The environment says where the world
    # is. A scripted arm against a containerised world proves the network
    # without a key and without spending anything.
    with ExitStack() as stack:
        if arguments.live:
            model: Any = _paid_model(arguments.arm)
        else:
            model = _scripted_for(arguments.incident or arguments.resume or "", arguments.arm)
            if arguments.arm == HARNESS:
                # The Lead builds its specialists from the seat map, so a
                # scripted top-level model is not a scripted run: undriven,
                # the first dispatch reaches for a paid one. `--live` is meant
                # to be the only way to spend.
                stack.enter_context(driven_by(_seat_scripts()))

        endpoints = endpoints_for()
        if arguments.resume:
            # Only remote. In one process there is nothing to resume: the world
            # and the operator died together, and an incident that outlived
            # neither of them is not the situation this answers.
            if not endpoints:
                raise SystemExit("--resume needs a world to re-attach to; set SHIFT_GATEWAY_URL")
            record = resume(
                arguments.resume,
                arm=arguments.arm,
                model=model,
                endpoints=endpoints,
                run_id=where.name,
            )
            written = _write(record, where)
            print(f"{record.incident_id} {record.arm}: resumed, {_verdict(record)} -> {written}")
            return 0

        assert case is not None
        if endpoints:
            record = run_remote(
                case, arm=arguments.arm, model=model, endpoints=endpoints, run_id=where.name
            )
        else:
            record = run_arm(
                case,
                model=model,
                arm=arguments.arm,
                max_requests=_budgets_for(arguments.arm),
                run_id=where.name,
            ).record()

    written = _write(record, where)
    print(f"{record.incident_id} {record.arm}: {_verdict(record)} -> {written}")
    return 0


def run_shift(
    directory: str | Path,
    *,
    arm: Arm = "baseline",
    out: str | Path | None = None,
    scripts: dict[str, Any] | None = None,
    model: Any = None,
) -> ShiftRecord:
    """A whole day: each incident in order, over one memory.

    `model` is what drives it. Left unset the day is scripted, which is what
    the suite and a container run want. Given one, it drives every incident and
    the seats build on their own map rather than on the offline scripts — the
    four paid shifts the deliverable promises are this, and they were
    unreachable while the models were chosen in here.

    `Shift` decides the order and owns the store; `run_arm` does the work and
    is pointed at that store, which is the whole of what the incidents share.
    A snapshot is taken after each one, so any incident can be re-run against
    the memory as it stood when it opened.

    An incident that fails does not end the day. Verdicts are per incident,
    and a shift that stopped at the first failure could only ever report one.

    `scripts` overrides what drives a named incident, which is how a test asks
    for a day where the first one goes badly.

    Re-running into one directory starts from an empty store rather than the
    one the last run left, so the same command twice is the same record.

    Snapshot paths are stored relative to the run directory and with forward
    slashes. An absolute path would differ between two runs of one day and
    break the byte comparison that is this suite's whole point, and it would
    mean nothing to a reader holding the directory somewhere else.
    """
    from contextlib import ExitStack

    from shift.operator.seats import driven_by

    where = _destination(out)

    # A shift starts with an empty store. Without this, running twice into one
    # `--out` opens the store the last run left and the day inherits its own
    # notes — the second record holds a correction of a correction, and the
    # command that writes the milestone record uses an explicit `--out`.
    store = where / "memory.db"
    store.unlink(missing_ok=True)
    day = Shift(Path(directory) / SHIFT_FILE, memory_path=store)

    # What drives each incident offline. A day of `CAREFUL` would have the
    # second one believing the note, because reading the board and acting on
    # it is exactly the wrong move there.
    # One policy for the whole day on the orchestrated arm. The baseline needs
    # a different script for the second incident, because reading the board and
    # acting on it is exactly the wrong move there; the Lead gets there by
    # recalling the note first, so it needs no special case.
    #
    # A paid day takes none of it: the model decides what to do, which is the
    # thing being measured. `scripts` still wins where a caller named one,
    # because that is how a test asks for an incident that goes badly.
    paid = model is not None
    driving: dict[str, Any] = dict(scripts or {})

    records: list[IncidentRecord] = []
    snapshots: list[str] = []
    with ExitStack() as stack:
        if arm == HARNESS and not paid:
            # The Lead builds its specialists itself, from the seat map. Left
            # alone they reach for two paid models and the day dies at the
            # first dispatch; driven by the baseline's script they reach for
            # `list_alerts`, which the Lead does not hold.
            #
            # Not on a paid day, where reaching for those models is the point.
            stack.enter_context(driven_by(_seat_scripts()))
        for position, incident_id in enumerate(day.incidents, start=1):
            default = model if paid else _scripted_for(incident_id, arm)
            run = run_arm(
                day.case_path(incident_id),
                model=driving.get(incident_id, default),
                arm=arm,
                name=None if paid else SCRIPTED,
                max_requests=_budgets_for(arm),
                memory_path=day.memory.path,
                role=day.role,
                shift_id=day.id,
                run_id=where.name,
            )
            record = run.record()
            records.append(record)
            (where / record.filename).write_text(record.to_json(), encoding="utf-8")
            snapshots.append(day.snapshot(position).relative_to(where).as_posix())

    written = ShiftRecord(
        shift_id=day.id,
        arm=arm,
        version=shift.MILESTONE,
        commit=head_commit(),
        incidents=records,
        handover=_handover(day),
        snapshots=snapshots,
    )
    (where / written.filename).write_text(written.to_json(), encoding="utf-8")
    return written


def _handover(day: Shift) -> dict[str, Any]:
    """What the day hands over, and what it took out of service doing so.

    `MemoryStore.all()` includes superseded records and `evaluate`'s memory
    rule does not, so one list under `memory` had the record disagreeing with
    the scorer about what the day left behind — and the replay presenting a
    note the shift had just corrected as part of the handover.

    The retired ones are kept rather than dropped: "this was corrected today"
    is exactly what a handover is for.
    """
    held = [note.public() for note in day.memory.all()]
    return {
        "memory": [note for note in held if note.get("status") == ACTIVE],
        "retired": [note for note in held if note.get("status") != ACTIVE],
    }


def run_remote(
    case: Path,
    *,
    arm: Arm,
    model: Any,
    endpoints: dict[str, str],
    run_id: str = UNKNOWN,
) -> IncidentRecord:
    """The world is somewhere else and owns everything.

    Remote rather than paid: a scripted model over these same endpoints is how
    the two-container path gets exercised for nothing.

    The suite never reaches this, since a test that did would need a container.
    What it covers is the endpoint mapping handed in and the key refusal above.
    """
    import httpx2

    from shift.operator.facts import described_by

    base = os.getenv(CONTROL_URL, DEFAULT_CONTROL).rstrip("/")
    token = os.environ.get("SHIFT_CONTROL_TOKEN", "")
    headers = {"authorization": f"Bearer {token}"}

    with httpx2.Client(base_url=base, headers=headers, timeout=30.0) as control:
        opened = control.post("/incident", json={"case": str(case)})
        opened.raise_for_status()
        body = opened.json()
        incident_id, tokens = body["incident_id"], body["tokens"]

        with (
            described_by(_describer(control, incident_id)),
            working(incident_id, run_id=run_id),
            filling() as mirror,
        ):
            result, usage = _drive(arm, model, endpoints, tokens, body["brief"])
        return _recorded(control, incident_id, arm, model, result, usage, mirror.by_seat())


def _describer(control: Any, incident_id: str) -> Any:
    """The gates run operator-side in both topologies, same code. Only the
    facts come from elsewhere, there being no simulator on this side."""

    def ask_the_world(action: str, target: str, ref: str | None) -> dict[str, Any]:
        answer = control.post(
            f"/incident/{incident_id}/describe",
            json={"action": action, "target": target, "confirmation_ref": ref},
        )
        answer.raise_for_status()
        return dict(answer.json())

    return ask_the_world


def _recorded(
    control: Any,
    incident_id: str,
    arm: Arm,
    model: Any,
    result: Any,
    usage: dict[str, Any],
    seats: dict[str, str] | None = None,
) -> IncidentRecord:
    """Close the incident, score it, and write down what the run left behind."""
    from shift.evaluate.trajectory import Produced, scored

    messages = list(result.all_messages())
    closed = control.post(
        f"/incident/{incident_id}/close",
        json={
            "report": report_as_dict(result.output),
            "model_input": model_input_text(messages),
            "input_tokens": usage["input_tokens"],
        },
    )
    closed.raise_for_status()
    evaluation = closed.json()

    report = _claimed(report_as_dict(result.output))
    trace = control.get(f"/incident/{incident_id}/trace").json()
    # No notes on this side: the store is the world's and a remote record
    # carries none, so the correction check does not apply and says so.
    ours = [
        {"name": name, "verdict": verdict_of(held), "detail": detail}
        for name, held, detail in scored(Produced(report=report, trace=trace, notes=[]))
    ]
    return IncidentRecord(
        incident_id=incident_id,
        arm=arm,
        version=shift.MILESTONE,
        commit=head_commit(),
        report=report,
        trace=trace,
        checks=[_check(check) for check in evaluation.get("checks", [])] + ours,
        usage=usage,
        # `_model_name` because the arm may be scripted here, and a record
        # is serialised strictly: a `FunctionModel` would raise rather than be
        # stringified into something that reads like a model id.
        models={arm: _model_name(model)},
        effects=control.get(f"/incident/{incident_id}/actions").json(),
        refusals=refusals_in(messages),
        seats=dict(seats or {}),
        latency=latency_of(messages),
        passed=evaluation.get("passed") and all(check["verdict"] != "fail" for check in ours),
    )


def resume(
    incident_id: str,
    *,
    arm: Arm,
    model: Any,
    endpoints: dict[str, str],
    run_id: str = UNKNOWN,
) -> IncidentRecord:
    """Work an incident the world still has open, holding only its id.

    Nothing is handed over and nothing was kept. The keys are not read back
    because they are not stored: `gates.acted` derives one from the action and
    the target, so the same intent computes the same key in this process as in
    the one that died, and the operator finds out an action has already been
    taken by asking rather than by remembering.

    What has to be read back is the evidence. `justified` reads step numbers
    off the mirror, and the mirror went with the process.
    """
    import httpx2
    from pydantic_ai.exceptions import UsageLimitExceeded

    from shift.operator.client import TraceMirror
    from shift.operator.facts import described_by

    base = os.getenv(CONTROL_URL, DEFAULT_CONTROL).rstrip("/")
    token = os.environ.get("SHIFT_CONTROL_TOKEN", "")
    with httpx2.Client(
        base_url=base, headers={"authorization": f"Bearer {token}"}, timeout=30.0
    ) as control:
        found = standing(control, incident_id)
        mirror = TraceMirror.rebuilt(found["trace"])
        with (
            described_by(_describer(control, incident_id)),
            working(incident_id, run_id=run_id),
        ):
            try:
                result, usage = _drive(
                    arm, model, endpoints, found["tokens"], found["brief"], mirror
                )
            except UsageLimitExceeded as exceeded:
                raise SystemExit(
                    f"{incident_id}: {exceeded}. The incident is left open and the world "
                    "keeps its trace, so resuming again carries on rather than restarting."
                ) from exceeded
        return _recorded(control, incident_id, arm, model, result, usage)


def standing(control: Any, incident_id: str) -> dict[str, Any]:
    """One open incident, whole, or `KeyError` if the world no longer has it.

    `KeyError` and not a class of our own: `World.get` raises it and the
    control surface answers 404 for it, so this is the same failure having
    crossed a network. A world that restarted rather than an operator is not
    a resumable situation, and it has to say so rather than look empty.
    """
    answer = control.get(f"/incident/{incident_id}")
    if answer.status_code == 404:
        raise KeyError(incident_id)
    answer.raise_for_status()
    found = dict(answer.json())
    if not found.get("mounted"):
        raise KeyError(f"{incident_id} is no longer served; a later incident took its ports")
    return found


def _drive(
    arm: Arm,
    model: Any,
    endpoints: dict[str, str],
    tokens: dict[str, str],
    brief: dict[str, Any],
    mirror: Any = None,
) -> tuple[Any, dict[str, Any]]:
    """Build the arm operator-side and run it against the world's endpoints.

    `mirror` is supplied only when resuming, where it carries the reads made
    before the restart. A fresh one is the ordinary case.

    The ceiling is the arm's own, and it bounds this process rather than the
    incident: a resumed run cannot know what the one that died already spent.
    Unbounded, a model that starts looping here spends until someone notices.
    """
    from pydantic_ai.usage import UsageLimits

    from meridian.agent_runtime import IncidentDeps, identity_for
    from shift.operator.client import TraceMirror

    module = import_module(ARMS[arm])
    allowed = _budgets_for(arm)
    cap = _run_cap(allowed, getattr(module, "SEAT", None))
    # The operator holds no simulator, so neither `deps.tools` nor the brief
    # is reachable. The toolsets take endpoints and the brief comes back from
    # the control surface, which is the whole difference between the paths.
    deps = IncidentDeps(
        tools=None,  # type: ignore[arg-type]
        identity=identity_for(ROLE),
        budgets=dict(allowed) if isinstance(allowed, dict) else {},
    )
    mirror = mirror if mirror is not None else TraceMirror()
    agent = module.build_agent(model)
    result = agent.run_sync(
        module.build_prompt(brief, deps),
        deps=deps,
        toolsets=module.build_toolsets(deps, endpoints, tokens, mirror),
        usage_limits=UsageLimits(request_limit=cap),
    )
    return result, _spent(result, cap=cap, scripted=_model_name(model) == SCRIPTED)


def _paid_model(arm: Arm) -> Any:
    """The model a live run spends on, with every key it needs demanded first.

    Before anything is opened. A run refused after the world is up has already
    cost a container and a wrong impression of what works.

    `require_seat_keys` as well, on the orchestrated arm. It is the first point
    where one run can need **two** providers: with the Resolver elsewhere, a
    preflight that checked only the top-level model passes and the day dies at
    the first dispatch having already paid for the Lead and Triage. Nothing
    called it until the shift could be paid for, which is where three incidents
    of fan-out made it worth the one check.
    """
    model = default_model()
    require_api_key(model)
    if arm == HARNESS:
        from shift.operator.seats import require_seat_keys

        require_seat_keys()
    return model


def _destination(out: str | Path | None) -> Path:
    """Where this run's record goes, settled before the run starts.

    Before and not after, because the run id stamped on every span is this
    directory's name. Chosen once the run is over, a span raised during it
    would carry no run id and the write-up could not tell this run's model
    time from an earlier run's in the collector's one file.
    """
    directory = Path(out) if out else RUNS / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _write(record: IncidentRecord, directory: Path) -> Path:
    path = directory / record.filename
    path.write_text(record.to_json(), encoding="utf-8")
    return path


def _verdict(record: IncidentRecord) -> str:
    if record.error:
        return f"no report ({record.error})"
    if record.passed is None:
        return "unscored"
    failures = [check["name"] for check in record.checks if check["verdict"] == "fail"]
    return "passed" if record.passed else f"failed on {', '.join(failures)}"


def _claimed(report: dict[str, Any]) -> dict[str, Any]:
    """The report, with whether it claims recovery written alongside.

    Derived here rather than asked of the model, which could then answer it
    twice and differently. `meridian.evaluate` decides which statuses count as
    a claim and is the side that scores one, so the rule is read from there;
    the operator cannot, being fenced off from it, and restating the set there
    would be two definitions of the same thing.
    """
    return report | {"claims_recovery": claims_recovery(report)} if report else report


def _call(call: Any) -> dict[str, Any]:
    return {
        "step": call.step,
        "tick": call.tick,
        "time": call.time,
        "tool": call.tool,
        "args": call.args,
        "result": call.result,
        "error": call.error,
    }


def _ours(run: IncidentRun) -> list[tuple[str, bool, str]]:
    """The checks a case file cannot state, scored over what the run produced.

    Ours rather than the case's because `meridian.evaluate` matches literal
    substrings, and two of these were written against the scripted fixtures'
    own wording as a result. `shift/evaluate/trajectory.py` says which and why.
    """
    from shift.evaluate.trajectory import Produced, scored

    return scored(
        Produced(
            report=report_as_dict(run.report),
            trace=[_call(call) for call in run.trace],
            notes=_memory(run),
        )
    )


def _also_scored(run: IncidentRun) -> None:
    """Add them to the run's own evaluation, in place.

    Into `evaluation.checks` and not beside it, because `passed` is a property
    over that list — so one list is the verdict, and nothing downstream has to
    remember a second one exists.
    """
    from meridian.evaluate import Check

    if run.evaluation is None:
        return
    run.evaluation.checks.extend(Check(name, held, detail) for name, held, detail in _ours(run))


def _check(check: Any) -> dict[str, Any]:
    """A check and its verdict, from either an `evaluate.Check` or the dict the
    control surface sends back."""
    if isinstance(check, dict):
        return {
            "name": check["name"],
            "verdict": verdict_of(bool(check["passed"])),
            "detail": check.get("detail", ""),
        }
    return {"name": check.name, "verdict": verdict_of(check.passed), "detail": check.detail}


def _memory(run: IncidentRun) -> list[dict[str, Any]]:
    """The shift's notes as this incident left them.

    One incident is not a shift, so this is empty until the shift runner
    carries one store across the day. It is on the record so the replay can
    show the memory growing without reopening a store it must not touch.
    """
    store = run.extra.get("memory")
    return [] if store is None else [note.public() for note in store.all()]


def _model_name(model: Any) -> str:
    return model if isinstance(model, str) else SCRIPTED


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="shift.duty.run", description=__doc__)
    # One or the other, and `required=True` on neither: a parser that insisted
    # on `--incident` would make `--shift` unreachable.
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--incident", help="case id under scenarios/day-one/cases")
    what.add_argument("--shift", help="a shift directory, e.g. scenarios/day-one")
    what.add_argument("--resume", help="the id of an incident the world still has open")
    parser.add_argument("--arm", choices=sorted(ARMS), default="baseline")
    parser.add_argument("--live", action="store_true", help="pay for a real model")
    parser.add_argument("--out", help="write here instead of runs/<timestamp>/")
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
