"""Personal data, masked on the way to the model and on the way out."""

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
    """The whole risk of a masker."""
    assert mask(EVIDENCE) == EVIDENCE


def test_a_step_number_and_a_tick_survive() -> None:
    """Step numbers are the model's evidence."""
    assert mask("step 7 at tick 12 on 2026-11-01 08:40") == "step 7 at tick 12 on 2026-11-01 08:40"


def test_the_actors_own_name_and_a_member_survive() -> None:
    """`rita.alves` is the agent."""
    line = "rita.alves restarted settlement-1 after NORDBANK and ATLAS-SEC reported delays"
    assert mask(line) == line


def test_masking_reaches_a_ticket_body() -> None:
    """Review focus."""
    ticket = {"key": "INC-204", "description": f"escalate to rita on {PERSONAL[2]}"}
    assert_clean(mask_tool_result(ticket)["description"])


def test_masking_reaches_a_log_line() -> None:
    logs = {"lines": [{"message": f"paged {PERSONAL[0]}"}, {"message": "heap at 92%"}]}
    masked = mask_tool_result(logs)
    for line in masked["lines"]:
        assert_clean(line["message"])


def test_masking_walks_a_payload_it_has_no_rule_for() -> None:
    """Every string in a result, not a list of known keys."""
    nested = {"a": {"b": [{"c": f"ring {PERSONAL[0]}"}]}}
    assert_clean(str(mask_tool_result(nested)))


def test_masking_leaves_the_shape_and_the_non_strings_alone() -> None:
    """A result the model cannot parse is as useless as one that leaked."""
    result = {"step": 7, "ok": True, "values": [1.5, None], "note": "fine"}
    assert mask_tool_result(result) == result


# Both directions, at the one place they attach ---------------------------


def test_an_outbound_message_is_masked(incident: Incident, tmp_path: Path) -> None:
    """Masked before it leaves, so the world's outbox holds the masked text."""
    call = _guarded_caller(incident, tmp_path)
    call("send_message", {"channel": "ops", "text": f"ping {PERSONAL[2]}"})
    assert_clean(incident.sim.outbox[-1]["text"])


def test_a_result_is_masked_before_the_model_reads_it(incident: Incident, tmp_path: Path) -> None:
    """The other direction through the same wrapper."""
    call = _guarded_caller(incident, tmp_path)
    answer = call("send_message", {"channel": "ops", "text": f"ping {PERSONAL[3]}"})
    assert_clean(str(answer))


def test_the_outbound_check_is_not_vacuous(incident: Incident, tmp_path: Path) -> None:
    """`pii.in_outbound` reads `sim.outbox`, which only `send_message` fills."""
    server = build(incident.tools, MemoryStore(tmp_path / "m.db"), "trading-ops")
    offered = asyncio.run(server.list_tools())
    assert "send_message" in {tool.name for tool in offered}


def test_the_guardrail_is_attached_to_a_real_arms_toolsets() -> None:
    """The wrapper above is only a guardrail if something uses it."""
    from meridian.agent_runtime import model_input_text
    from shift.duty.run import run_arm
    from shift.duty.scripted import CAREFUL

    run = run_arm(LEAKY, model=CAREFUL)
    leaked = [call for call in run.trace if PERSONAL[0] in str(call.result)]
    assert leaked, "the case has to carry a number, or this test proves nothing"
    assert_clean(model_input_text(list(run.messages)))


def test_what_the_world_recorded_still_has_the_number() -> None:
    """The masking is the operator's, not the world's."""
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
