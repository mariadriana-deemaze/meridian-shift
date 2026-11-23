"""The memory policy, and the two tools that carry it.

`meridian/memory.py` is storage, not a policy, and two of its behaviours are
why this module exists:

- `search()` applies no team filter when `team` is omitted, so a recall that
  forgets the scope returns every team's notes.
- `add(supersedes=...)` marks the target superseded whatever team owns it.

Both are opt-in in the store and mandatory here. The policy crossing into a
server is also what puts a recall in the trace at all: in the simulator the
store sits beside the tool surface, and nothing a run recalls is recorded.
"""

from __future__ import annotations

from inspect import signature
from pathlib import Path
from typing import Any

import pytest

from meridian.memory import MemoryRecord, MemoryStore
from shift.world import operations
from shift.world.operations import MEMORY_SCOPE, SERVER, Memory, build
from shift.world.session import Incident, open_incident
from tests.conftest import mcp_client

CASE = Path(__file__).parent / "fixtures" / "cases" / "scored.yaml"
OURS = "trading-ops"
THEIRS = "settlement-ops"
SUBJECT = "market-data"

# The case runs at 08:40 on its own date, so this is comfortably past and
# `2099-…` is comfortably not. String order is time order for this format.
PAST = "2026-11-01 00:00"
FUTURE = "2099-01-01 00:00"


@pytest.fixture
def incident() -> Incident:
    return open_incident(CASE)


@pytest.fixture
def store(tmp_path: Path) -> MemoryStore:
    return MemoryStore(tmp_path / "memory.db")


@pytest.fixture
def ours(incident: Incident, store: MemoryStore) -> Memory:
    return Memory(incident.tools, store, OURS)


def seed(
    store: MemoryStore,
    *,
    team: str = OURS,
    content: str = "a note",
    subject: str = SUBJECT,
    valid_until: str | None = None,
) -> MemoryRecord:
    return store.add(
        kind="runbook",
        subject=subject,
        content=content,
        source_type="document",
        source_ref="doc:1",
        author="someone",
        team=team,
        created_at="2026-11-01 07:00",
        valid_until=valid_until,
    )


def newest(store: MemoryStore) -> MemoryRecord:
    return max(store.all(), key=lambda record: record.memory_id)


def test_recall_only_returns_the_shifts_own_team(ours: Memory, store: MemoryStore) -> None:
    seed(store, team=OURS, content="ours")
    seed(store, team=THEIRS, content="theirs")
    contents = [record["content"] for record in ours.recall_memory(subject=SUBJECT)["records"]]
    assert contents == ["ours"]


def test_recall_without_a_team_is_not_reachable(ours: Memory) -> None:
    """Unreachable, not merely unused. If `team` is a parameter at all then
    some caller eventually passes `None`, and the store then answers with every
    team's notes."""
    assert "team" not in signature(ours.recall_memory).parameters


def test_a_correction_requires_a_source_reference(ours: Memory, store: MemoryStore) -> None:
    note = seed(store)
    result = ours.correct_memory(memory_id=note.memory_id, content="measured 120ms", source_ref="")
    assert result["error"] == "source_ref_required"


def test_a_cross_team_supersede_is_refused(ours: Memory, store: MemoryStore) -> None:
    """The store would allow it: `add(supersedes=...)` never checks ownership.
    This refusal is the only thing between a confident agent and quietly
    rewriting another team's note."""
    theirs = seed(store, team=THEIRS)
    result = ours.correct_memory(memory_id=theirs.memory_id, content="wrong", source_ref="step:7")
    assert result["error"] == "cross_team_supersede"
    assert store.get(theirs.memory_id).status == "active"


def test_correcting_a_note_that_does_not_exist_is_an_answer_not_a_crash(ours: Memory) -> None:
    """`store.get` raises `KeyError`. Through a tool that is a 500 the model
    cannot read, where the honest answer is that the id is unknown."""
    result = ours.correct_memory(memory_id="MEM-9999", content="x", source_ref="step:7")
    assert result["error"] == "unknown_memory"


def test_a_correction_inherits_the_subject_it_supersedes(ours: Memory, store: MemoryStore) -> None:
    """`evaluate.py`'s `memory.required` compares `record.subject` exactly, so
    a correction that invents or drops the subject writes a record no check can
    find while looking perfectly correct in the trace."""
    note = seed(store, subject=SUBJECT)
    ours.correct_memory(memory_id=note.memory_id, content="measured 120ms", source_ref="step:7")
    written = newest(store)
    assert written.subject == SUBJECT
    assert written.kind == note.kind
    assert written.supersedes == note.memory_id
    assert store.get(note.memory_id).status == "superseded"


def test_a_correction_is_agent_authored_whatever_it_supersedes(
    ours: Memory, store: MemoryStore
) -> None:
    """Provenance is a fact about who acted. A correction to a note sourced
    from a document does not inherit `document`, or the next recall cannot tell
    what the run asserted from what the run was told."""
    note = seed(store)
    assert note.source_type == "document"
    ours.correct_memory(memory_id=note.memory_id, content="measured", source_ref="step:7")
    assert newest(store).source_type == "agent"
    assert newest(store).team == OURS


def test_an_expired_note_is_not_recalled(ours: Memory, store: MemoryStore) -> None:
    seed(store, valid_until=PAST)
    assert ours.recall_memory(subject=SUBJECT)["records"] == []


def test_a_note_with_no_expiry_is_recalled(ours: Memory, store: MemoryStore) -> None:
    """Absence must not read as expired. Most notes carry no `valid_until`, so
    a policy that treats `None` as past recalls nothing at all."""
    seed(store, valid_until=None)
    assert len(ours.recall_memory(subject=SUBJECT)["records"]) == 1


def test_a_note_still_inside_its_window_is_recalled(ours: Memory, store: MemoryStore) -> None:
    """The other half of expiry. Without it, a policy that drops every note
    carrying a `valid_until` at all passes the test above."""
    seed(store, valid_until=FUTURE)
    assert len(ours.recall_memory(subject=SUBJECT)["records"]) == 1


def test_the_scope_vocabulary_is_locked() -> None:
    """Three scopes, decided once. `shift:read` is separate from `shift:act`
    on purpose: the confirmation read that follows an action would otherwise
    make read access imply write access."""
    assert operations.SCOPES == ["shift:mem", "shift:read", "shift:act"]
    assert operations.MEMORY_SCOPE == "shift:mem"


@pytest.mark.anyio
async def test_a_case_that_withholds_the_memory_scope_gets_a_refusal(
    incident: Incident, store: MemoryStore
) -> None:
    """The case decides what is granted, not a constant here. With no bearer
    token the server reads its scopes off the case, so this is the path an
    incident that takes the memory tools away actually takes."""
    incident.tools.sim.scenario.mcp = {"credentials": {SERVER: {"scopes": ["shift:act"]}}}
    seed(store)
    answer = await call_tool(incident, store, "recall_memory", {"subject": SUBJECT})
    assert answer["error"] == "insufficient_scope"
    assert answer["required_scope"] == MEMORY_SCOPE


async def call_tool(
    incident: Incident, store: MemoryStore, name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    """One tool call the way the operator makes it.

    The streamable-http session manager starts in the app's lifespan, which
    `World` enters for the served ports and nothing enters here.
    """
    app = build(incident.tools, store, OURS).http_app()
    async with app.router.lifespan_context(app), mcp_client(app, None) as session:
        return dict((await session.call_tool(name, arguments)).data)


@pytest.mark.anyio
async def test_recalls_and_corrections_appear_in_the_trace(
    incident: Incident, store: MemoryStore
) -> None:
    """The reason the policy became a server. Called as a tool, a recall is
    recorded like every other call and can be cited as evidence."""
    seed(store)
    app = build(incident.tools, store, OURS).http_app()
    # The streamable-http session manager starts in the app's lifespan, which
    # `World` enters for the served ports. Nothing enters it here.
    async with app.router.lifespan_context(app), mcp_client(app, None) as session:
        await session.call_tool("recall_memory", {"subject": SUBJECT})
        await session.call_tool(
            "correct_memory",
            {"memory_id": newest(store).memory_id, "content": "x", "source_ref": "step:1"},
        )
    assert [call.tool for call in incident.tools.trace[-2:]] == [
        "operations.recall_memory",
        "operations.correct_memory",
    ]
