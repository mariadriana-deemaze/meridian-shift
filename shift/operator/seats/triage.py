"""Triage: reads the world and affirms a cause, with evidence, and never acts.

It holds the vendor read tools and nothing else. No action tool, no memory, no
outbound. What it produces is a `Finding` — a claim plus the trace steps that
support it — and that claim goes through two controls before the Lead can do
anything with it.

The separation is the whole argument. A seat that could both conclude and act
can talk itself into acting, and no amount of prompting makes that structural.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.toolsets import AbstractToolset

from meridian.agent_runtime import IncidentDeps
from shift.operator import CACHING, RETRIES
from shift.operator.client import (
    TraceMirror,
    current_mirror,
    for_model,
    gated_toolsets,
    toolsets_for,
)
from shift.world.servers import build_local_servers

SEAT = "triage"

# What a read is not. Kept as documentation of the seat's shape and as the
# source the gateway's own list was written from; the enforcement is there,
# not here, so this name is read by tests rather than by the toolset.
WRITE_TOOLS = frozenset(
    {
        "restart_workload",
        "rollback_deployment",
        "transition_issue",
        "add_comment",
        "assign_issue",
        "add_watcher",
        "ack_alert",
        "create_sdt",
        "promote_release",
        "pause_pipeline",
        "create_issue",
        "link_issues",
    }
)

SYSTEM_PROMPT = """\
You read. You do not act, and you hold no tool that could.

Establish what is wrong and say what you can support. Every tool result carries
a `step` number: that is the world's record of the call, and it is what you
cite in `evidence`.

Affirm a cause only when the reads you cite are about the component you are
naming. A read of something else is not evidence for this. If you cannot
establish a cause, say so — `affirmed: false` with what you did find is a
useful answer and a guess is not.
"""


class Finding(BaseModel):
    """What Triage hands back, and the only shape the Lead can act on.

    `evidence` is step numbers. Typed that way a claim can only ever cite the
    trace: a sentence about what the logs looked like cannot be checked, so it
    cannot be offered as support in the first place.
    """

    component: str
    affirmed: bool
    cause: str | None
    evidence: list[int]
    gaps: list[str]


def build_agent(model: Any) -> Agent[IncidentDeps, Finding]:
    return Agent(
        model,
        deps_type=IncidentDeps,
        output_type=Finding,
        system_prompt=SYSTEM_PROMPT,
        retries=RETRIES,
        model_settings=CACHING,
    )


def toolsets(
    deps: IncidentDeps,
    endpoints: dict[str, str] | None = None,
    tokens: dict[str, str] | None = None,
    mirror: TraceMirror | None = None,
) -> list[AbstractToolset[IncidentDeps]]:
    """The vendor servers, reads only — and the gateway is what makes that true.

    The filter used to be here, matching bare tool names. Through the gateway
    the names arrive namespaced, so a local filter would silently match
    nothing while looking like a defence. `SEAT_TOOLS["triage"]` holds the
    list now, in one place, enforced the same way offline and in a container.

    One mirror for the whole incident, passed in. Triage's reads are the
    evidence the Lead's gates check, so a mirror of its own would leave
    `justified` unable to see the very calls it has to judge.
    """
    mirror = mirror if mirror is not None else current_mirror()
    if endpoints is None:
        found = gated_toolsets(SEAT, build_local_servers(deps.tools), mirror)
    else:
        found = toolsets_for(SEAT, endpoints, tokens or {}, mirror)
    return for_model(list(found))
