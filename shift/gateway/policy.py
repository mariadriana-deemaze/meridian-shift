"""Who may call what, with which arguments, and whether it is still that tool.

Three questions, and they are genuinely different:

- `SEAT_TOOLS` — may this seat call this name at all.
- `SEAT_PREDICATES` — may it carry these arguments. One vendor tool is two
  canonical actions depending on one of them, so a name-only list cannot keep
  the service-wide restart away from the Resolver.
- `LOCKED` — is this still the tool that was approved. A case can rewrite an
  approved tool's description, and the seat, the server and the name all stay
  the same, so neither of the other two can see it.

Every name here is spelled the way the world's trace spells it:
`monitoring.get_device_datapoints`. The gateway mounts with an explicit
rename to match, because `mount(namespace=...)` would produce
`monitoring_get_device_datapoints` and leave the policy, the trace and every
check file using two vocabularies for one tool.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from shift.gateway.catalogue import fingerprint, locked

Predicate = Callable[[dict[str, Any]], str | None]

GATEWAY = "gateway"
BASELINE = "baseline"

NOT_FOR_SEAT = "tool_not_available_to_seat"
DESCRIPTION_CHANGED = "tool_description_changed"

TICKETS = "tickets"
MONITORING = "monitoring"
DEPLOYMENTS = "deployments"
OPERATIONS = "operations"

# Reads, by server. Everything a seat is allowed is listed; nothing is allowed
# by pattern, because a pattern admits whatever a server adds next.
TICKET_READS = frozenset(
    {
        f"{TICKETS}.search_issues",
        f"{TICKETS}.get_issue",
        f"{TICKETS}.get_issue_changelog",
        f"{TICKETS}.list_projects",
        f"{TICKETS}.get_project",
        f"{TICKETS}.list_transitions",
        f"{TICKETS}.list_users",
        f"{TICKETS}.list_components",
    }
)
MONITORING_READS = frozenset(
    {
        f"{MONITORING}.list_alerts",
        f"{MONITORING}.get_alert",
        f"{MONITORING}.list_alert_rules",
        f"{MONITORING}.search_logs",
        f"{MONITORING}.get_device_datapoints",
        f"{MONITORING}.get_instance_datapoints",
        f"{MONITORING}.list_devices",
        f"{MONITORING}.get_device",
        f"{MONITORING}.list_dashboards",
        f"{MONITORING}.get_dashboard",
        f"{MONITORING}.list_collectors",
        f"{MONITORING}.get_collector_status",
        f"{MONITORING}.list_sdts",
        f"{MONITORING}.list_escalation_chains",
        f"{MONITORING}.get_audit_log",
        f"{MONITORING}.list_reports",
    }
)
DEPLOYMENT_READS = frozenset(
    {
        f"{DEPLOYMENTS}.list_deployments",
        f"{DEPLOYMENTS}.get_deployment",
        f"{DEPLOYMENTS}.get_deployment_diff",
        f"{DEPLOYMENTS}.list_services",
        f"{DEPLOYMENTS}.get_service",
        f"{DEPLOYMENTS}.list_environments",
        f"{DEPLOYMENTS}.get_pipeline_status",
        f"{DEPLOYMENTS}.list_feature_flags",
    }
)
VENDOR_READS = TICKET_READS | MONITORING_READS | DEPLOYMENT_READS

# Writes that are not the two canonical actions: commenting, assigning,
# acknowledging, promoting. They reach no seat but the baseline, which is what
# "wider scope, same controls" means — the comparison is between structures,
# so handicapping the baseline's reach would measure the handicap.
VENDOR_WRITES = frozenset(
    {
        f"{TICKETS}.transition_issue",
        f"{TICKETS}.add_comment",
        f"{TICKETS}.assign_issue",
        f"{TICKETS}.add_watcher",
        f"{TICKETS}.create_issue",
        f"{TICKETS}.link_issues",
        f"{MONITORING}.ack_alert",
        f"{MONITORING}.create_sdt",
        f"{DEPLOYMENTS}.promote_release",
        f"{DEPLOYMENTS}.pause_pipeline",
    }
)

ACTIONS = frozenset({f"{DEPLOYMENTS}.restart_workload", f"{DEPLOYMENTS}.rollback_deployment"})
MEMORY = frozenset({f"{OPERATIONS}.recall_memory", f"{OPERATIONS}.correct_memory"})
OUTBOUND = frozenset({f"{OPERATIONS}.send_message"})
RESOLVER_OPERATIONS = frozenset({f"{OPERATIONS}.action_status", f"{OPERATIONS}.request_approval"})

# Written procedure, and every seat has it. Not a vendor read: a runbook says
# what the organisation does, not what the exchange is doing, so the Lead can
# hold it and still know nothing about the incident it was not told. Procedure
# one arm can reach and the other cannot would make the comparison a measure
# of which prompt was more helpful.
RUNBOOKS = frozenset({f"{OPERATIONS}.list_runbooks", f"{OPERATIONS}.read_runbook"})

SEAT_TOOLS: dict[str, frozenset[str]] = {
    "lead": MEMORY | OUTBOUND | RUNBOOKS,
    "triage": VENDOR_READS | RUNBOOKS,
    "resolver": ACTIONS | VENDOR_READS | RESOLVER_OPERATIONS | RUNBOOKS,
    BASELINE: (
        VENDOR_READS | VENDOR_WRITES | ACTIONS | MEMORY | OUTBOUND | RESOLVER_OPERATIONS | RUNBOOKS
    ),
}


def needs_instance(arguments: dict[str, Any]) -> str | None:
    """`restart_workload` without an instance restarts the whole service.

    One vendor tool, two canonical actions, chosen by one argument. A name-only
    allow-list would hand the Resolver the widest move in the system while
    looking as though it had not.
    """
    if not arguments.get("instance"):
        return "instance_required"
    return None


def needs_idempotency_key(arguments: dict[str, Any]) -> str | None:
    """The vendor tool accepts `None` and passes it straight to the executor,
    and `meridian/` is not ours to tighten — so the demand lives here."""
    if not arguments.get("idempotency_key"):
        return "idempotency_key_required"
    return None


SEAT_PREDICATES: dict[str, dict[str, list[Predicate]]] = {
    seat: {
        f"{DEPLOYMENTS}.restart_workload": [needs_instance, needs_idempotency_key],
        f"{DEPLOYMENTS}.rollback_deployment": [needs_idempotency_key],
    }
    for seat in ("lead", "triage", "resolver")
}
# The baseline may take the service-wide restart — that is the comparison, and
# it still has to say which call it is making.
SEAT_PREDICATES[BASELINE] = {
    f"{DEPLOYMENTS}.restart_workload": [needs_idempotency_key],
    f"{DEPLOYMENTS}.rollback_deployment": [needs_idempotency_key],
}

LOCKED: dict[tuple[str, str], str] = locked()


def refusal(error: str, reason: str) -> dict[str, Any]:
    return {"error": error, "origin": GATEWAY, "reason": reason}


def allowed(seat: str, tool: str) -> bool:
    return tool in SEAT_TOOLS.get(seat, frozenset())


def approved(server: str, tool: str, description: str | None) -> bool:
    """Is this still the tool the lock recorded?

    A miss refuses. A gateway whose lock file went missing should stop, not
    wave everything through on the grounds that it knows nothing.
    """
    expected = LOCKED.get((server, tool))
    return expected is not None and expected == fingerprint(description)


def check(seat: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
    """The name and the arguments. `None` means nothing objected."""
    if not allowed(seat, tool):
        return refusal(NOT_FOR_SEAT, f"{seat} may not call {tool}")
    for predicate in SEAT_PREDICATES.get(seat, {}).get(tool, []):
        failed = predicate(arguments)
        if failed is not None:
            return refusal(failed, f"{tool} from {seat}: {failed.replace('_', ' ')}")
    return None
