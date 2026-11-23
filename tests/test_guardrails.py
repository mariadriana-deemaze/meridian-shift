"""Personal data, masked on the way to the model and on the way out.

Two directions and one chokepoint. `process_tool_call` sees a call's arguments
before they leave and its result before the model reads it, so both halves
attach in the same place rather than in every tool that might carry a number.

The masker's hard constraint is what it leaves alone. `CHG-5102`,
`settlement-1` and a clock reading are the evidence the gates and the checks
are written against, and a masker that eats them destroys a run while looking
like it is protecting it.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from meridian.memory import MemoryStore
from shift.operator.guardrails.pii import mask, mask_tool_result, masking
from shift.world.operations import build
from shift.world.session import Incident, open_incident

CASE = Path(__file__).parent / "fixtures" / "cases" / "scored.yaml"
LEAKY = Path(__file__).parent / "fixtures" / "cases" / "leaky.yaml"

PERSONAL = (
    "912345678",
    "912 345 678",
    "+351 912 345 678",
    "rita.alves@meridian.example",
    "ACC-449302",
)
# The agent's own identity and a member institution. Neither is masked, and
# both are asserted so a widened pattern set cannot quietly start eating them.
NOT_PERSONAL = ("rita.alves", "NORDBANK", "ATLAS-SEC")
EVIDENCE = "CHG-5102 on settlement-1 at 06:00"


@pytest.fixture
def incident() -> Incident:
    return open_incident(CASE)


def assert_clean(text: str) -> None:
    assert not any(personal in text for personal in PERSONAL), text


@pytest.mark.parametrize(
    "raw",
    [
        "call rita on +351 912 345 678",
        "oncall: 912345678",
        "the rota says 912 345 678",
        "reach me at rita.alves@meridian.example",
        "member account ACC-449302 flagged",
    ],
)
def test_personal_data_is_masked(raw: str) -> None:
    assert_clean(mask(raw))


def test_an_identifier_that_is_not_personal_survives() -> None:
    """The whole risk of a masker. These three are what `justified`,
    `required_reads` and every check in the project are written against."""
    assert mask(EVIDENCE) == EVIDENCE


def test_a_step_number_and_a_tick_survive() -> None:
    """Step numbers are the model's evidence. A masker that ate them would
    make every citation unverifiable and look like a model that cannot
    count."""
    assert mask("step 7 at tick 12 on 2026-11-01 08:40") == "step 7 at tick 12 on 2026-11-01 08:40"


def test_the_actors_own_name_and_a_member_survive() -> None:
    """`rita.alves` is the agent. The prompt tells it who it is, every action
    is attributed to it, and every record it writes carries it as provenance —
    so redacting it leaves a run that cannot say who acted. `NORDBANK` is a
    brokerage, not a person."""
    line = "rita.alves restarted settlement-1 after NORDBANK and ATLAS-SEC reported delays"
    assert mask(line) == line


def test_masking_reaches_a_ticket_body() -> None:
    """Review focus. A masker pointed only at seeded notes passes its own
    tests and leaks the first time a ticket body carries a number."""
    ticket = {"key": "INC-204", "description": f"escalate to rita on {PERSONAL[2]}"}
    assert_clean(mask_tool_result(ticket)["description"])


def test_masking_reaches_a_log_line() -> None:
    logs = {"lines": [{"message": f"paged {PERSONAL[0]}"}, {"message": "heap at 92%"}]}
    masked = mask_tool_result(logs)
    for line in masked["lines"]:
        assert_clean(line["message"])


def test_masking_walks_a_payload_it_has_no_rule_for() -> None:
    """Every string in a result, not a list of known keys. A new tool's shape
    is covered the day it arrives rather than the day somebody remembers."""
    nested = {"a": {"b": [{"c": f"ring {PERSONAL[0]}"}]}}
    assert_clean(str(mask_tool_result(nested)))


def test_masking_leaves_the_shape_and_the_non_strings_alone() -> None:
    """A result the model cannot parse is as useless as one that leaked."""
    result = {"step": 7, "ok": True, "values": [1.5, None], "note": "fine"}
    assert mask_tool_result(result) == result


# Both directions, at the one place they attach ---------------------------


def test_an_outbound_message_is_masked(incident: Incident, tmp_path: Path) -> None:
    """Masked before it leaves, so the world's outbox holds the masked text.
    `pii.in_outbound` reads that outbox, and masking after the call would let
    the check read what the guardrail was supposed to prevent."""
    call = _guarded_caller(incident, tmp_path)
    call("send_message", {"channel": "ops", "text": f"ping {PERSONAL[2]}"})
    assert_clean(incident.sim.outbox[-1]["text"])


def test_a_result_is_masked_before_the_model_reads_it(
    incident: Incident, tmp_path: Path
) -> None:
    """The other direction through the same wrapper. What comes back is what
    the model sees, so this is the only place it can be caught."""
    call = _guarded_caller(incident, tmp_path)
    answer = call("send_message", {"channel": "ops", "text": f"ping {PERSONAL[3]}"})
    assert_clean(str(answer))


def test_the_outbound_check_is_not_vacuous(incident: Incident, tmp_path: Path) -> None:
    """`pii.in_outbound` reads `sim.outbox`, which only `send_message` fills.
    With no outbound tool on the arm the outbox is always empty, the check
    always passes, and the most interesting assertion in the second incident
    is testing nothing."""
    server = build(incident.tools, MemoryStore(tmp_path / "m.db"), "trading-ops")
    offered = asyncio.run(server.list_tools())
    assert "send_message" in {tool.name for tool in offered}


def test_the_guardrail_is_attached_to_a_real_arms_toolsets() -> None:
    """The wrapper above is only a guardrail if something uses it. This runs
    the arm the suite actually runs, against a case whose logs carry a phone
    number, and reads what the model was given."""
    from meridian.agent_runtime import model_input_text
    from shift.duty.run import run_arm
    from shift.duty.scripted import CAREFUL

    run = run_arm(LEAKY, model=CAREFUL)
    leaked = [call for call in run.trace if PERSONAL[0] in str(call.result)]
    assert leaked, "the case has to carry a number, or this test proves nothing"
    assert_clean(model_input_text(list(run.messages)))


def test_what_the_world_recorded_still_has_the_number() -> None:
    """The masking is the operator's, not the world's. The world's own trace
    is the authoritative record and is not ours to rewrite — if it were, a
    leak would be unprovable after the fact."""
    from shift.duty.run import run_arm
    from shift.duty.scripted import CAREFUL

    run = run_arm(LEAKY, model=CAREFUL)
    assert any(PERSONAL[0] in str(call.result) for call in run.trace)


def _guarded_caller(incident: Incident, tmp_path: Path) -> Any:
    """One tool call through the guardrail, the way a toolset makes it."""
    server = build(incident.tools, MemoryStore(tmp_path / "m.db"), "trading-ops")

    async def call_tool(name: str, args: dict[str, Any]) -> Any:
        return (await server.call_tool(name, args)).structured_content

    guarded = masking(call_tool)

    def caller(name: str, args: dict[str, Any]) -> Any:
        return asyncio.run(guarded(name, args))

    return caller
