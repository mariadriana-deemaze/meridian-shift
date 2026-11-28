"""Lead: orchestrates, remembers, reports — and reads nothing about the exchange.

It holds the memory tools, the one outbound tool, the runbooks and two
delegations. It has no vendor read and no action, so everything it knows about
the incident it was told by Triage and everything it does was done by the
Resolver. A runbook is not an exception: it says what the organisation does,
not what the exchange is doing.

`ask_triage` and `dispatch_resolver` are the only unnamespaced tools in the
system. They are operator-internal: they never cross the gateway and never
enter the world's trace, because nothing world-side happens when the Lead
delegates. That invisibility is why an incident's checks use a read as the
proxy for a hand-back rather than asserting on the dispatch itself.

The Lead holds outbound because it is the seat that reports and hands over —
and because an incident whose correct ending is *no action* never dispatches a
Resolver, so outbound held only there would leave the outbox empty and the
personal-data check passing for free.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic_ai import Agent, RunContext
from pydantic_ai.exceptions import UnexpectedModelBehavior, UsageLimitExceeded
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset
from pydantic_ai.usage import UsageLimits

from meridian.agent_runtime import IncidentDeps
from shift.operator import CACHING, PROCEDURE, RETRIES
from shift.operator.client import (
    TraceMirror,
    current_mirror,
    for_model,
    gated_toolsets,
    toolsets_for,
)
from shift.operator.contracts import IncidentReport, Verdict
from shift.operator.contracts.report import MITIGATED_MEANS
from shift.operator.facts import describe
from shift.operator.gates import authorize, justified
from shift.operator.seats import RESOLVER, TRIAGE, seat_models
from shift.operator.seats import resolver as resolver_seat
from shift.operator.seats import triage as triage_seat
from shift.world.servers import build_local_servers

SEAT = "lead"

# What the Lead may reach, kept as documentation of the seat's shape. The
# enforcement is the gateway's `SEAT_TOOLS`; this is what the tests read.
LEAD_TOOLS = frozenset(
    {"recall_memory", "correct_memory", "send_message", "list_runbooks", "read_runbook"}
)

DEFAULT_BUDGET = 20

# How many findings control 1 may refuse before the Lead stops asking. One
# correction and then let go, which is the rule `ATTEMPTS` applies to a read
# that drops: a seat that still cannot cite after being told why is not going
# to, and the alternative is spending the run's ceiling to find that out.
AFFIRM_ATTEMPTS = 2

# The actions a dispatch may name, as a type rather than as prose.
#
# The schema is what carries this. Left a free string the Lead guessed, and the
# guesses cost six dispatches on a paid run: `restart_instance` on a component
# rather than an instance, a version string for a target, a change id for an
# action that takes none. `describe_action` resolves a component for these three
# names and no others, so anything else arrives at `authorize` as a target that
# names nothing — which reads in the record as the world denying a real
# instance.
#
# The baseline reaches the same actions through a vendor tool whose schema
# spells its arguments out, so declaring them here is parity rather than help.
Action = Literal["restart_instance", "restart_service", "rollback_change"]

SYSTEM_PROMPT = f"""\
You run the incident. You hold no tool that reads the exchange and none that
changes it.

Ask Triage what is wrong. It answers with a component, whether it could affirm
a cause, and the trace steps supporting it. Only an affirmed finding can be
dispatched, and only with the evidence it carried.

Recall what your team already knows before you rely on it, and correct a note
that turns out to be wrong — with what you measured, not with an opinion.

{PROCEDURE}

When you are done, report. `evidence` is step numbers, never prose. If nothing
was established, say so in `status` and list what you could not establish in
`gaps` rather than guessing. {MITIGATED_MEANS}"""


def build_agent(model: Any) -> Agent[IncidentDeps, IncidentReport]:
    return Agent(
        model,
        deps_type=IncidentDeps,
        output_type=IncidentReport,
        system_prompt=SYSTEM_PROMPT,
        retries=RETRIES,
        model_settings=CACHING,
    )


def toolsets(
    deps: IncidentDeps,
    endpoints: dict[str, str] | None = None,
    tokens: dict[str, str] | None = None,
    mirror: TraceMirror | None = None,
    models: dict[str, str] | None = None,
) -> list[AbstractToolset[IncidentDeps]]:
    """Memory, outbound, and the two seats the Lead can reach.

    The narrowing used to happen here, by keeping the `operations` toolset and
    filtering it to three names. Through the gateway there is one toolset and
    its id says nothing, so that filter would have kept everything or nothing
    depending on how it was written. `SEAT_TOOLS["lead"]` is the list now, and
    it is the same list the containers enforce.
    """
    mirror = mirror if mirror is not None else current_mirror()
    models = models or seat_models()
    if endpoints is None:
        mine = gated_toolsets(
            SEAT, build_local_servers(deps.tools, deps.memory, _team(deps)), mirror
        )
    else:
        mine = toolsets_for(SEAT, endpoints, tokens or {}, mirror)
    return for_model([*mine, _delegations(deps, endpoints, tokens, mirror, models)])


def _team(deps: IncidentDeps) -> str:
    return str(deps.identity.get("team", ""))


def _delegations(
    deps: IncidentDeps,
    endpoints: dict[str, str] | None,
    tokens: dict[str, str] | None,
    mirror: TraceMirror,
    models: dict[str, str],
) -> FunctionToolset[IncidentDeps]:
    """The two seats, reached as tools.

    Unnamespaced on purpose: nothing world-side happens when the Lead
    delegates, so there is no `server.tool` these could honestly be called.
    """

    # What control 1 said about the last finding. Triage is rebuilt for every
    # ask, so without this the seat that made an uncitable claim is never told
    # why it was refused and makes the same claim again, until the request
    # ceiling stops the run. The baseline reads its own refusals off the tool
    # result `gated` hands back, so this is parity rather than help: the
    # verdict travels and nothing is added to it.
    refused_before: list[str] = []

    async def ask_triage(ctx: RunContext[IncidentDeps], question: str) -> dict[str, Any]:
        """Ask Triage what is wrong. It reads and affirms; it cannot act."""
        if len(refused_before) >= AFFIRM_ATTEMPTS:
            # Said in the vocabulary `_run_seat` already uses for a seat that
            # ran out, because it is the same answer: the Lead has to report
            # what it could not establish rather than ask again.
            return {
                "error": "exhausted",
                "seat": TRIAGE,
                "reason": (
                    f"control 1 refused {len(refused_before)} findings; the last was "
                    f"{refused_before[-1]}"
                ),
            }
        agent = triage_seat.build_agent(models[TRIAGE])
        finding = await _run_seat(
            ctx,
            agent,
            _told(question, refused_before),
            TRIAGE,
            triage_seat.toolsets(ctx.deps, endpoints, tokens, mirror),
        )
        if isinstance(finding, dict):
            return finding

        # Control 0 is the seat's own output type, enforced by pydantic-ai and
        # surfaced by `_run_seat` as a `contract` refusal. `contracts.validate`
        # is not it: that one asks whether something is an `IncidentReport`,
        # and a `Finding` is not one. Calling it here refused every finding
        # under the wrong control's name.
        if finding.affirmed:
            supported = justified(
                "affirm", finding.component, finding.evidence, mirror, finding.component
            )
            if not supported.allowed:
                refused_before.append(supported.reason)
                return _refused(supported)
        return finding.model_dump()

    async def dispatch_resolver(
        ctx: RunContext[IncidentDeps],
        component: str,
        cause: str,
        evidence: list[int],
        action: Action,
        target: str,
    ) -> dict[str, Any]:
        """Send an affirmed cause to the Resolver to act on.

        `target` is the identifier that `action` names: an instance id for
        `restart_instance` (`settlement-1`), a component for `restart_service`
        (`settlement`), a change id for `rollback_change` (`CHG-5088`).

        `authorize` runs here, before the Resolver is built at all. A seat
        dispatched for an action nobody may take has already cost a model
        request by the time its own gate refuses.
        """
        permitted = authorize(describe(ctx.deps, action, target))
        if not permitted.allowed:
            return _refused(permitted)

        agent = resolver_seat.build_agent(models[RESOLVER])
        brief = (
            f"{component}: {cause}. Evidence: {evidence}. "
            f"Apply {action} to {target} and confirm it."
        )
        outcome = await _run_seat(
            ctx,
            agent,
            brief,
            RESOLVER,
            resolver_seat.toolsets(ctx.deps, endpoints, tokens, mirror),
        )
        return outcome if isinstance(outcome, dict) else outcome.model_dump()

    return FunctionToolset([ask_triage, dispatch_resolver], id="seats")


async def _run_seat(
    ctx: RunContext[IncidentDeps],
    agent: Any,
    prompt: str,
    seat: str,
    seat_toolsets: list[AbstractToolset[IncidentDeps]],
) -> Any:
    """One seat's run, under its own budget, against the shared usage counter.

    Two things have to hold at once. `usage=ctx.usage` is what makes this
    seat's tokens reach the run's total; without it the fan-out is invisible
    and `max_input_tokens` cannot fail for this arm. But a shared counter
    already holds what the Lead spent, so the limit is `spent + allowance` or
    it is a cap on the whole run rather than this seat's share.

    Running out is a result, not the end of the incident. The Lead is told and
    reports the gap, which is what the per-seat budget exists to allow. So is a
    seat that cannot produce its own output type: that is control 0, and it
    comes back named rather than ending the run with a traceback.
    """
    allowance = _budget(ctx.deps, seat)
    try:
        result = await agent.run(
            prompt,
            deps=ctx.deps,
            toolsets=seat_toolsets,
            usage_limits=UsageLimits(request_limit=ctx.usage.requests + allowance),
            usage=ctx.usage,
        )
    except UsageLimitExceeded:
        return {
            "error": "exhausted",
            "seat": seat,
            "reason": f"{seat} stopped after {allowance} request(s) without answering",
        }
    except UnexpectedModelBehavior as wrong:
        return _refused(
            Verdict(
                allowed=False,
                origin="contract",
                reason=f"{seat} did not answer in the shape it was asked for: {wrong}",
            )
        )
    return result.output


def _budget(deps: IncidentDeps, seat: str) -> int:
    budgets: Mapping[str, int] = getattr(deps, "budgets", None) or {}
    value = budgets.get(seat, DEFAULT_BUDGET)
    return value if isinstance(value, int) else DEFAULT_BUDGET


def _told(question: str, refused: list[str]) -> str:
    """The question, carrying what control 1 said last time if it said no."""
    if not refused:
        return question
    return f"{question}\n\nControl 1 refused your last finding: {refused[-1]}"


def _refused(verdict: Verdict) -> dict[str, Any]:
    return {"error": "refused", "origin": verdict.origin, "reason": verdict.reason}
