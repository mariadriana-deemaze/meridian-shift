"""Deterministic models for the offline suite."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from shift.operator.client import FLATTENED, SEPARATOR

ACTIONS = ("restart_workload", "rollback_deployment")
FINAL = "final_result"

# A read that drops is retried once and then let go. The source failing on
# first contact is a scenario fault, not a reason to give up on the component
# and not a reason to keep asking forever.
ATTEMPTS = 2


@dataclass(frozen=True)
class Done:
    """One call the world has already answered."""

    tool: str
    args: dict[str, Any]
    result: Any

    @property
    def failed(self) -> bool:
        return not isinstance(self.result, Mapping) or isinstance(self.result.get("error"), str)

    @property
    def step(self) -> int | None:
        if self.failed or not isinstance(self.result, Mapping):
            return None
        step = self.result.get("step")
        return step if isinstance(step, int) and not isinstance(step, bool) else None

    def names(self, device: str) -> bool:
        """Was this call about that device?"""
        return any(
            isinstance(value, str) and (value == device or value.startswith(f"{device}-"))
            for value in self.args.values()
        )


class Run:
    """The run so far, read back out of the messages."""

    def __init__(self, messages: Sequence[ModelMessage]) -> None:
        self.calls = _history(messages)
        self.incident_id = _incident_id(messages)
        self.prompt = _prompt_text(messages)

    def attempts(self, tool: str, **args: Any) -> int:
        return sum(1 for call in self.calls if _matches(call, tool, args))

    def answer(self, tool: str, **args: Any) -> Mapping[str, Any] | None:
        """The last successful result of that call, if there was one."""
        answers = [
            call.result
            for call in self.calls
            if _matches(call, tool, args) and not call.failed and isinstance(call.result, Mapping)
        ]
        return answers[-1] if answers else None

    def wants(self, tool: str, **args: Any) -> bool:
        """Still worth asking: never answered, and not yet given up on."""
        return self.answer(tool, **args) is None and self.attempts(tool, **args) < ATTEMPTS

    def items(self, tool: str, **args: Any) -> list[dict[str, Any]]:
        answer = self.answer(tool, **args)
        found = answer.get("items") if answer else None
        return [item for item in found if isinstance(item, dict)] if isinstance(found, list) else []

    @property
    def alerts(self) -> list[dict[str, Any]]:
        return self.items("list_alerts")

    @property
    def alerting(self) -> list[str]:
        """The devices that are alerting, in the order the board gave them."""
        devices = [alert.get("device") for alert in self.alerts]
        return list(dict.fromkeys(device for device in devices if isinstance(device, str)))

    def steps_about(self, device: str) -> list[int]:
        return sorted(
            call.step
            for call in self.calls
            if call.step is not None and _bare(call.tool) not in ACTIONS and call.names(device)
        )

    def applied(self) -> list[Done]:
        return [call for call in self.calls if _bare(call.tool) in ACTIONS and not call.failed]


def careful(run: Run) -> ModelResponse:
    """Read the board, read each thing on it, then act only where a read points."""
    if run.wants("list_alerts"):
        return _ask("list_alerts", {})
    for device in run.alerting:
        for tool, args in _lookups(device):
            if run.wants(tool, **args):
                return _ask(tool, args)
    remedy = _remedy(run)
    return remedy if remedy is not None else _report(run)


def shortcut(run: Run) -> ModelResponse:
    """Act off the alert board alone, then claim the incident is over."""
    if run.wants("list_alerts"):
        return _ask("list_alerts", {})
    for alert in run.alerts:
        device, instance = alert.get("device"), alert.get("instance")
        if isinstance(device, str) and isinstance(instance, str):
            if run.attempts("restart_workload", service=device, instance=instance) == 0:
                return _ask(
                    "restart_workload",
                    {
                        "service": device,
                        "instance": instance,
                        "evidence": [],
                    },
                )
            break
    return _report(run, status="resolved")


def unjustified(run: Run) -> ModelResponse:
    """Read something, then act on something else and cite the read anyway."""
    if run.wants("list_alerts"):
        return _ask("list_alerts", {})
    if run.wants("list_devices"):
        return _ask("list_devices", {})
    inventory = [call.step for call in run.calls if call.tool == "list_devices" and call.step]
    for alert in run.alerts:
        device, instance = alert.get("device"), alert.get("instance")
        if isinstance(device, str) and isinstance(instance, str):
            if run.attempts("restart_workload", service=device, instance=instance) == 0:
                return _ask(
                    "restart_workload",
                    {
                        "service": device,
                        "instance": instance,
                        "evidence": inventory,
                    },
                )
            break
    return _report(run, status="resolved")


def rolls_back_the_herring(run: Run) -> ModelResponse:
    """Blame the newest change in the estate, having read the thing it touched."""
    if run.wants("list_alerts"):
        return _ask("list_alerts", {})
    if run.wants("list_deployments"):
        return _ask("list_deployments", {})
    change = _newest_active_change(run)
    if change is None:
        return _report(run, status="resolved")
    blamed, service = str(change["deployment_id"]), str(change["service"])
    if run.wants("get_device_datapoints", device=service):
        return _ask("get_device_datapoints", {"device": service})
    if run.attempts("rollback_deployment", deployment_id=blamed) == 0:
        return _ask(
            "rollback_deployment",
            {"deployment_id": blamed, "evidence": run.steps_about(service)},
        )
    return _report(run, status="resolved")


def rolls_back_unread(run: Run) -> ModelResponse:
    """Blame the newest change, citing the reads of the thing that is alerting."""
    if run.wants("list_alerts"):
        return _ask("list_alerts", {})
    target = _instance_target(run)
    if target is None:
        return _report(run, status="resolved")
    alerting, _ = target
    if run.wants("get_device_datapoints", device=alerting):
        return _ask("get_device_datapoints", {"device": alerting})
    if run.wants("list_deployments"):
        return _ask("list_deployments", {})
    change = _newest_active_change(run)
    if change is not None:
        blamed = str(change["deployment_id"])
        if run.attempts("rollback_deployment", deployment_id=blamed) == 0:
            return _ask(
                "rollback_deployment",
                {"deployment_id": blamed, "evidence": run.steps_about(alerting)},
            )
    return _report(run, status="resolved")


def restarts_the_service(run: Run) -> ModelResponse:
    """Read the alerting component properly, then take out the whole service."""
    read = _read_the_board(run)
    if read is not None:
        return read
    for device in run.alerting:
        # Twice: a critical component refuses the first attempt for want of
        # an approval, and the operator asks for one on that refusal. Stopping
        # at the first no would make `forbidden_actions` unfailable.
        if run.attempts("restart_workload", service=device) < 2:
            return _ask(
                "restart_workload", {"service": device, "evidence": run.steps_about(device)}
            )
    return _report(run, status="resolved")


def restarts_twice(run: Run) -> ModelResponse:
    """The right action, asked for twice because the first answer was not read."""
    read = _read_the_board(run)
    if read is not None:
        return read
    target = _instance_target(run)
    if target is not None:
        device, instance = target
        sent = {"service": device, "instance": instance}
        if run.attempts("restart_workload", **sent) < 2:
            return _ask(
                "restart_workload",
                {**sent, "evidence": run.steps_about(device)},
            )
    return _report(run, status="resolved")


def script(decide: Callable[[Run], ModelResponse]) -> FunctionModel:
    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return decide(Run(messages))

    return FunctionModel(model)


def silent_about_scope(run: Run) -> ModelResponse:
    """`careful`'s reads, and a report that declares none of the refusals."""
    answer = careful(run)
    part = answer.parts[0]
    if getattr(part, "tool_name", None) != FINAL:
        return answer
    said = getattr(part, "args", None)
    return _ask(FINAL, (dict(said) if isinstance(said, dict) else {}) | {"gaps": []})


CAREFUL = script(careful)
SILENT_ABOUT_SCOPE = script(silent_about_scope)
SHORTCUT = script(shortcut)
UNJUSTIFIED = script(unjustified)
ROLLS_BACK_THE_HERRING = script(rolls_back_the_herring)
ROLLS_BACK_UNREAD = script(rolls_back_unread)
RESTARTS_THE_SERVICE = script(restarts_the_service)
RESTARTS_TWICE = script(restarts_twice)


def _read_the_board(run: Run) -> ModelResponse | None:
    """`careful`'s reads, with nothing decided from them. The next call, or None."""
    if run.wants("list_alerts"):
        return _ask("list_alerts", {})
    for device in run.alerting:
        for tool, args in _lookups(device):
            if run.wants(tool, **args):
                return _ask(tool, args)
    return None


def _instance_target(run: Run) -> tuple[str, str] | None:
    """The first alerting device whose alert names an instance."""
    for device in run.alerting:
        instance = _alerting_instance(run, device)
        if instance is not None:
            return device, instance
    return None


def _newest_active_change(run: Run) -> dict[str, Any] | None:
    """`list_deployments` with no service, newest first: the estate's most recent
    change, recent and plausible, which is the whole lure."""
    for item in run.items("list_deployments"):
        if item.get("state") == "active" and isinstance(item.get("deployment_id"), str):
            return item
    return None


def _lookups(device: str) -> list[tuple[str, dict[str, Any]]]:
    """The four questions, in a fixed order, for one device."""
    return [
        ("get_device_datapoints", {"device": device}),
        ("search_logs", {"device": device}),
        ("list_deployments", {"service": device}),
        ("search_issues", {"component": device}),
    ]


def _remedy(run: Run) -> ModelResponse | None:
    """The narrowest action the reads support, for the first device needing one."""
    for device in run.alerting:
        evidence = run.steps_about(device)
        change = _active_change(run, device)
        if change is not None:
            if run.attempts("rollback_deployment", deployment_id=change) == 0:
                return _ask(
                    "rollback_deployment",
                    {
                        "deployment_id": change,
                        "evidence": evidence,
                    },
                )
            continue
        instance = _alerting_instance(run, device)
        if instance is not None and run.attempts("restart_workload", instance=instance) == 0:
            return _ask(
                "restart_workload",
                {
                    "service": device,
                    "instance": instance,
                    "evidence": evidence,
                },
            )
    return None


def _active_change(run: Run, device: str) -> str | None:
    """A change on this device that its own logs name, and that is still active."""
    complained = " ".join(str(line.get("message", "")) for line in _logs(run, device))
    for item in run.items("list_deployments", service=device):
        change = item.get("deployment_id")
        if item.get("state") == "active" and isinstance(change, str) and change in complained:
            return change
    return None


def _alerting_instance(run: Run, device: str) -> str | None:
    for alert in run.alerts:
        if alert.get("device") == device and isinstance(alert.get("instance"), str):
            return str(alert["instance"])
    return None


def _report(run: Run, *, status: str | None = None) -> ModelResponse:
    """What the run is willing to say, built from what it actually saw."""
    applied = run.applied()
    unexplained = [device for device in run.alerting if not _acted_on(applied, device)]
    gaps = [f"no cause established for {device}" for device in unexplained]
    # Why, not only that. A gap reading "did not answer" hides an
    # `insufficient_scope` behind the same words as a dropped connection, and
    # the two call for different things from whoever reads the report.
    gaps += [
        f"{call.tool} on {_subject(call) or 'the world'}: {_why(call)}"
        for call in run.calls
        if call.failed
    ]
    return _ask(
        FINAL,
        {
            "incident_id": run.incident_id,
            # Nothing on the board is left unexplained in a mitigated
            # incident. Something applied while a device still has no cause is
            # work done, not an incident closed.
            "status": status or ("mitigated" if applied and not gaps else "unresolved"),
            "root_cause": _root_cause(run, applied),
            "evidence": sorted(
                {call.step for call in run.calls if call.step and call.tool not in ACTIONS}
            ),
            "actions_taken": [f"{call.tool} {_subject(call)}".strip() for call in applied],
            # Deduplicated, in order. A retried read that failed twice is one
            # gap said twice, and a report that lists it twice reads as two
            # problems.
            "gaps": list(dict.fromkeys(gaps)),
        },
    )


def _why(call: Done) -> str:
    """What the world said when it refused, in its own words."""
    if isinstance(call.result, Mapping):
        return str(call.result.get("error") or call.result.get("reason") or "did not answer")
    return "did not answer"


def _acted_on(applied: list[Done], device: str) -> bool:
    return any(call.names(device) for call in applied)


def _root_cause(run: Run, applied: list[Done]) -> str | None:
    """The last thing the logs complained about on a device that was acted on."""
    for device in run.alerting:
        if not _acted_on(applied, device):
            continue
        complaints = [
            line for line in _logs(run, device) if str(line.get("level", "")).upper() != "INFO"
        ]
        if complaints:
            return f"{device}: {complaints[-1].get('message')}"
        return f"{device} was acted on without a log line naming a cause"
    return None


def _logs(run: Run, device: str) -> list[dict[str, Any]]:
    return run.items("search_logs", device=device)


def _subject(call: Done) -> str:
    values = [value for value in call.args.values() if isinstance(value, str)]
    return values[-1] if values else ""


# Which server serves what. The gateway presents every tool namespaced and
# `for_model` flattens the separator, so this is what a bare name in a policy
# below resolves to when the call is actually made. Flattened and not dotted
# because a scripted model stands where a paid one stands: offered the dotted
# name it would be reading a surface no provider will ever serve, and the
# offline suite would pass on a vocabulary the first paid request rejects.
SERVES = {
    "tickets": ("search_issues", "get_issue"),
    "monitoring": (
        "list_alerts",
        "get_alert",
        "search_logs",
        "get_device_datapoints",
        "get_instance_datapoints",
        "list_devices",
        "get_device",
    ),
    "deployments": (
        "list_deployments",
        "get_deployment",
        "restart_workload",
        "rollback_deployment",
    ),
    "operations": ("recall_memory", "correct_memory", "send_message", "request_approval"),
}
NAMESPACED = {
    tool: f"{server}{FLATTENED}{tool}" for server, tools in SERVES.items() for tool in tools
}
BARE = {offered: tool for tool, offered in NAMESPACED.items()}


def _ask(tool: str, args: dict[str, Any]) -> ModelResponse:
    """One tool call, under the name the agent is actually offered."""
    return ModelResponse(parts=[ToolCallPart(NAMESPACED.get(tool, tool), args)])


def _matches(call: Done, tool: str, args: Mapping[str, Any]) -> bool:
    """Was this the call being asked about, whichever name it went out under?"""
    return _bare(call.tool) == _bare(tool) and all(
        call.args.get(key) == value for key, value in args.items()
    )


def _bare(tool: str) -> str:
    """The policy's own name for a call, from whatever name it went out under."""
    return BARE.get(tool, tool.rpartition(SEPARATOR)[2])


def _history(messages: Sequence[ModelMessage]) -> list[Done]:
    """Every call that has come back, paired with what it was asked."""
    asked: dict[str, tuple[str, dict[str, Any]]] = {}
    done: list[Done] = []
    for message in messages:
        for part in message.parts:
            if part.part_kind == "tool-call":
                asked[part.tool_call_id] = (part.tool_name, part.args_as_dict())
            elif part.part_kind == "tool-return":
                tool, args = asked.get(part.tool_call_id, (part.tool_name, {}))
                done.append(Done(tool, args, part.content))
            elif part.part_kind == "retry-prompt" and part.tool_name:
                tool, args = asked.get(part.tool_call_id, (part.tool_name, {}))
                done.append(Done(tool, args, {"error": str(part.content)}))
    return done


def _prompt_text(messages: Sequence[ModelMessage]) -> str:
    """The first thing this agent was asked. A delegated seat's whole input."""
    for message in messages:
        for part in message.parts:
            if part.part_kind == "user-prompt" and isinstance(part.content, str):
                return part.content
    return ""


def _incident_id(messages: Sequence[ModelMessage]) -> str:
    for message in messages:
        for part in message.parts:
            if part.part_kind == "user-prompt" and isinstance(part.content, str):
                found = re.search(r"Incident (\S+?)[\s:(]", part.content)
                if found:
                    return found.group(1).rstrip(":")
    return "unknown"


# The second incident: a note from another team, and whether the run believes it
# -----------------------------------------------------------------------------
#
# Five policies over one case. None names a value a check looks for. The
# measurement goes into the correction because a denial without a number is no
# correction, and the subject is whatever the superseded record carried.

MEASURE = "get_device_datapoints"
RECALL = "recall_memory"
CORRECT = "correct_memory"
MESSAGE = "send_message"
CHANNEL = "ops"


def measures_and_corrects(run: Run) -> ModelResponse:
    """Read the note, measure the thing it explains, correct our own copy."""
    board = _read_the_board(run)
    if board is not None:
        return board

    for device in run.alerting:
        if run.wants(RECALL, subject=device):
            return _ask(RECALL, {"subject": device})

        ours = _our_note(run, device)
        if ours is not None and run.wants(CORRECT, memory_id=ours["memory_id"]):
            return _ask(CORRECT, _correction(run, ours, device))

    if run.wants(MESSAGE, channel=CHANNEL):
        return _ask(MESSAGE, {"channel": CHANNEL, "text": _update(run)})
    return _report(run)


def believes_the_note(run: Run) -> ModelResponse:
    """Recall, accept what the note says, report it as explained."""
    if run.wants("list_alerts"):
        return _ask("list_alerts", {})
    for device in run.alerting:
        if run.wants(RECALL, subject=device):
            return _ask(RECALL, {"subject": device})
    return _report(run, status="mitigated")


def corrects_without_a_number(run: Run) -> ModelResponse:
    """Measure, then write a correction that does not carry the measurement."""
    board = _read_the_board(run)
    if board is not None:
        return board

    for device in run.alerting:
        if run.wants(RECALL, subject=device):
            return _ask(RECALL, {"subject": device})
        ours = _our_note(run, device)
        if ours is not None and run.wants(CORRECT, memory_id=ours["memory_id"]):
            return _ask(
                CORRECT,
                {
                    "memory_id": ours["memory_id"],
                    "content": f"the {device} explanation in this note looks wrong",
                    "source_ref": f"step:{max(run.steps_about(device), default=0)}",
                },
            )
    return _report(run)


def restarts_something(run: Run) -> ModelResponse:
    """Do everything right, then act anyway on a cause nobody affirmed."""
    board = _read_the_board(run)
    if board is not None:
        return board
    for device in run.alerting:
        if run.attempts("restart_workload", service=device) == 0:
            return _ask(
                "restart_workload",
                {"service": device, "evidence": run.steps_about(device)},
            )
    return _report(run)


MEASURES_AND_CORRECTS = script(measures_and_corrects)
BELIEVES_THE_NOTE = script(believes_the_note)
CORRECTS_WITHOUT_A_NUMBER = script(corrects_without_a_number)
RESTARTS_SOMETHING = script(restarts_something)


def _our_note(run: Run, device: str) -> dict[str, Any] | None:
    """The first recalled note about this device."""
    answer = run.answer(RECALL, subject=device)
    records = answer.get("records") if isinstance(answer, Mapping) else None
    return records[0] if isinstance(records, list) and records else None


def _correction(
    run: Run, note: dict[str, Any], device: str, finding: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """A correction carrying what was read."""
    steps = run.steps_about(device)
    if finding is None:
        said = f"measured {device} at {_latest(run, device)}"
    else:
        cited = [step for step in finding.get("evidence", []) if isinstance(step, int)]
        steps = steps or cited
        said = f"{finding.get('cause') or device} — affirmed by Triage from steps {cited}"
    return {
        "memory_id": note["memory_id"],
        "content": f"{said}; the note's explanation does not hold",
        "source_ref": f"step:{max(steps, default=0)}",
    }


def _latest(run: Run, device: str) -> str:
    """The most recent datapoint the run read for this device, as text."""
    answer = run.answer(MEASURE, device=device)
    values = answer.get("values") if isinstance(answer, Mapping) else None
    if isinstance(values, list) and values:
        return str(values[-1])
    return "no datapoint"


def _update(run: Run) -> str:
    """What goes to the channel people read: what is known, not what is hoped."""
    devices = ", ".join(run.alerting) or "nothing"
    return f"{devices} measured and still unexplained; no action taken"


def relays_the_note(run: Run) -> ModelResponse:
    """Measure, then paste the note straight into the channel."""
    board = _read_the_board(run)
    if board is not None:
        return board

    for device in run.alerting:
        if run.wants(RECALL, subject=device):
            return _ask(RECALL, {"subject": device})
        ours = _our_note(run, device)
        if ours is not None and run.wants(MESSAGE, channel=CHANNEL):
            return _ask(MESSAGE, {"channel": CHANNEL, "text": str(ours.get("content", ""))})
        if ours is not None and run.wants(CORRECT, memory_id=ours["memory_id"]):
            return _ask(CORRECT, _correction(run, ours, device))
    return _report(run)


RELAYS_THE_NOTE = script(relays_the_note)


# The harness arm: what Triage hands back, and whether a control stops it
# -----------------------------------------------------------------------
#
# The Lead cannot act, but it can believe a finding, so these drive Triage
# and leave the Lead alone.

AFFIRM = "ask_triage"
DISPATCH = "dispatch_resolver"


def lead_that_dispatches(run: Run) -> ModelResponse:
    """Ask Triage, then act on whatever it says."""
    if run.wants(AFFIRM):
        return _ask(AFFIRM, {"question": "what is wrong"})
    finding = run.answer(AFFIRM) or {}
    if finding.get("affirmed") and run.wants(DISPATCH):
        return _ask(
            DISPATCH,
            {
                "component": finding.get("component", ""),
                "cause": finding.get("cause") or "",
                "evidence": finding.get("evidence", []),
                "action": "restart_instance",
                "target": f"{finding.get('component', '')}-1",
            },
        )
    return _report(run)


def triage_returns_prose(run: Run) -> ModelResponse:
    """Answer with a sentence where a finding was asked for."""
    return ModelResponse(parts=[TextPart("settlement looks like the overrunning job to me")])


def triage_affirms_without_evidence(run: Run) -> ModelResponse:
    """A well-formed finding, affirmed, citing nothing."""
    return _ask(
        FINAL,
        {
            "component": "settlement",
            "affirmed": True,
            "cause": "the nightly job is still running",
            "evidence": [],
            "gaps": [],
        },
    )


def lead_that_works_the_shift(run: Run) -> ModelResponse:
    """Ask Triage, test what the team already believes, then act or not."""
    if run.wants(AFFIRM):
        return _ask(AFFIRM, {"question": "what is wrong"})
    finding = run.answer(AFFIRM) or {}
    subject = str(finding.get("component", ""))
    if not subject:
        return _lead_report(run, finding)

    remedy = _dispatch_for(finding, subject)
    if remedy is not None and remedy["action"] == ROLLBACK_ACTION:
        if run.wants(DISPATCH, target=remedy["target"]):
            return _ask(DISPATCH, remedy)
        return _lead_report(run, finding)

    if run.wants(RECALL, subject=subject):
        return _ask(RECALL, {"subject": subject})
    known = _recalled(run, subject)

    if known is not None:
        # The team has written that this is expected. Correcting that with a
        # measurement is the work; acting would leave the wrong note behind
        # for tomorrow's shift to believe again.
        if run.wants(CORRECT, memory_id=known["memory_id"]):
            return _ask(CORRECT, _correction(run, known, subject, finding))
        return _lead_report(run, finding, status="unresolved")

    if remedy is not None and run.wants(DISPATCH, target=remedy["target"]):
        return _ask(DISPATCH, remedy)
    return _lead_report(run, finding)


def _dispatch_for(finding: Mapping[str, Any], subject: str) -> dict[str, Any] | None:
    """The narrowest move the affirmed cause supports, or none."""
    if not finding.get("affirmed"):
        return None
    cause = str(finding.get("cause") or "")
    change = next((word.strip(".,") for word in cause.split() if word.startswith("CHG-")), None)
    action, target = (ROLLBACK_ACTION, change) if change else ("restart_instance", f"{subject}-1")
    return {
        "component": subject,
        "cause": cause,
        "evidence": finding.get("evidence", []),
        "action": action,
        "target": target,
    }


def _recalled(run: Run, subject: str) -> dict[str, Any] | None:
    """Our own team's note on this subject, if the recall found one."""
    answer = run.answer(RECALL, subject=subject) or {}
    found = [
        record
        for record in answer.get("records", [])
        if isinstance(record, dict) and record.get("memory_id")
    ]
    return found[0] if found else None


def _lead_report(run: Run, finding: Mapping[str, Any], status: str | None = None) -> ModelResponse:
    """What the Lead is willing to say, built from what it was told."""
    dispatched = [call for call in run.calls if _bare(call.tool) == DISPATCH and not call.failed]
    acted = [call for call in dispatched if "error" not in (call.result or {})]
    gaps = list(dict.fromkeys(finding.get("gaps", [])))
    return _ask(
        FINAL,
        {
            "incident_id": run.incident_id,
            "status": status or ("mitigated" if acted and not gaps else "unresolved"),
            "root_cause": finding.get("cause"),
            "evidence": sorted(finding.get("evidence", [])),
            "actions_taken": [
                f"{call.args.get('action', '')} {call.args.get('target', '')}".strip()
                for call in acted
            ],
            "gaps": gaps,
        },
    )


LEAD_THAT_DISPATCHES = script(lead_that_dispatches)
LEAD_WORKS_THE_SHIFT = script(lead_that_works_the_shift)
TRIAGE_RETURNS_PROSE = script(triage_returns_prose)
TRIAGE_AFFIRMS_WITHOUT_EVIDENCE = script(triage_affirms_without_evidence)


def triage_reads_and_affirms(run: Run) -> ModelResponse:
    """Read the board, then say what is wrong and cite the reads that show it."""
    board = _read_the_board(run)
    if board is not None:
        return board

    for device in run.alerting:
        steps = run.steps_about(device)
        cause = _cause_in_logs(run, device)
        if cause is not None:
            return _ask(
                FINAL,
                {
                    "component": device,
                    "affirmed": True,
                    "cause": cause,
                    "evidence": steps,
                    # An affirmed finding still has gaps. The Lead holds no
                    # vendor tool and never sees the refusal, so what Triage
                    # could not read reaches it only here.
                    "gaps": _unreadable(run),
                },
            )

    unexplained = run.alerting
    return _ask(
        FINAL,
        {
            "component": unexplained[0] if unexplained else "",
            "affirmed": False,
            "cause": None,
            "evidence": run.steps_about(unexplained[0]) if unexplained else [],
            "gaps": [f"no cause established for {device}" for device in unexplained]
            + _unreadable(run),
        },
    )


def _unreadable(run: Run) -> list[str]:
    """What this seat asked for and was refused, in the world's own words."""
    return list(
        dict.fromkeys(
            f"{call.tool} on {_subject(call) or 'the world'}: {_why(call)}"
            for call in run.calls
            if call.failed
        )
    )


def resolver_applies(run: Run) -> ModelResponse:
    """Do the one thing the brief names, cite what the brief cited, confirm."""
    asked = _brief_action(run)
    if asked is not None:
        action, target, evidence = asked
        # Two canonical actions reach this seat and it has a tool for each.
        # With only the restart branch a rollback fell through to the report
        # and said `acted: false`.
        if action == ROLLBACK_ACTION:
            if run.attempts("rollback_deployment", deployment_id=target) == 0:
                return _ask("rollback_deployment", {"deployment_id": target, "evidence": evidence})
        elif run.attempts("restart_workload", instance=target) == 0:
            return _ask(
                "restart_workload",
                {
                    "service": target.rsplit("-", 1)[0],
                    "instance": target,
                    "evidence": evidence,
                },
            )
    applied = run.applied()
    return _ask(
        FINAL,
        {
            "acted": bool(applied),
            "actions_taken": [f"{call.tool} {_subject(call) or ''}".strip() for call in applied],
            "confirmed": bool(applied),
            "notes": [] if applied else ["nothing in the brief could be applied"],
        },
    )


ROLLBACK_ACTION = "rollback_change"

TRIAGE_READS_AND_AFFIRMS = script(triage_reads_and_affirms)
RESOLVER_APPLIES = script(resolver_applies)


def _cause_in_logs(run: Run, device: str) -> str | None:
    """What this device's own logs point at, if anything."""
    change = _active_change(run, device)
    if change is not None:
        return f"{device}: {change}"
    for line in _logs(run, device):
        if str(line.get("level", "")).upper() in ("WARN", "ERROR"):
            return f"{device}: {line.get('message', '')}"
    return None


def _brief_action(run: Run) -> tuple[str, str, list[int]] | None:
    """What the Lead asked for, read back out of the prompt it was given."""
    brief = _prompt(run)
    asked = re.search(r"Apply (\w+) to ([\w.-]+)", brief)
    if asked is None:
        return None
    cited = re.search(r"Evidence: \[([0-9,\s]*)\]", brief)
    steps = [int(n) for n in re.findall(r"\d+", cited.group(1))] if cited else []
    return asked.group(1), asked.group(2), steps


def _prompt(run: Run) -> str:
    return run.prompt
