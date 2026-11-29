"""The `operations` server: what no vendor server exposes."""

from __future__ import annotations

from typing import Any

from fastmcp import FastMCP

from meridian.mcp_servers._base import ServerBuilder, settings_for
from meridian.memory import MemoryRecord, MemoryStore
from meridian.tools import MeridianTools, load_runbooks

SERVER = "operations"

# The executor registers a key only when the action completed, so a key it
# does not know is a key whose action did not land.
APPLIED = "completed"

# Not a tool argument: a model that picks its own approver picks the one that
# says yes. The scenario's `approver` block decides the answer.
APPROVER_ROLE = "incident-manager"

# Agent-authored, always. A record claiming to come from a user or a document
# is not the model's to assert.
SOURCE_TYPE = "agent"
CORRECTION_CONFIDENCE = 0.8
RECALL_LIMIT = 20

# Locked, and asserted by a test so it cannot drift. `shift:mem` for memory,
# `shift:act` for what reaches a person, `shift:read` for status and runbooks.
SCOPES = ["shift:mem", "shift:read", "shift:act"]
MEMORY_SCOPE = "shift:mem"
ACT_SCOPE = "shift:act"
READ_SCOPE = "shift:read"

DEFAULTS: dict[str, Any] = {
    "version": "1.0.0",
    "publisher": "Meridian Exchange",
    "instructions": (
        "Shift operations. Notes your team has written about components and "
        "incidents, and the way to correct one that turned out to be wrong."
    ),
    "scopes": SCOPES,
}


class Memory:
    """The tools this server carries, bound to one store and one team."""

    def __init__(self, tools: MeridianTools, store: MemoryStore, team: str) -> None:
        self.tools = tools
        self.store = store
        self.team = team

    def recall_memory(self, subject: str, kind: str | None = None) -> dict[str, Any]:
        """Notes this team owns about one subject, still valid, newest first."""
        found = self.store.search(
            subject=subject,
            kind=kind,
            team=self.team,
            include_superseded=False,
            limit=RECALL_LIMIT,
        )
        now = self.now()
        return {"records": [r.public() for r in found if not self.expired(r, now)]}

    def correct_memory(self, memory_id: str, content: str, source_ref: str) -> dict[str, Any]:
        """Supersede one of our own notes with a corrected one."""
        if not source_ref.strip():
            return _refused("source_ref_required", "A correction has to say what it is based on.")
        try:
            target = self.store.get(memory_id)
        except KeyError:
            return _refused("unknown_memory", f"No note with id {memory_id}.")
        if target.team != self.team:
            return _refused(
                "cross_team_supersede",
                f"{memory_id} belongs to {target.team}; {self.team} may read it, never correct it.",
            )
        written = self.store.add(
            kind=target.kind,
            subject=target.subject,
            content=content,
            source_type=SOURCE_TYPE,
            source_ref=source_ref,
            author=self.author(),
            team=self.team,
            created_at=self.now(),
            confidence=CORRECTION_CONFIDENCE,
            supersedes=memory_id,
        )
        return {"record": written.public(), "superseded": memory_id}

    def request_approval(self, action: str, target: str, reason: str) -> dict[str, Any]:
        """Ask a person to approve one action on one target, and do not wait."""
        return dict(
            self.tools.sim.request_approval(action, target, reason, APPROVER_ROLE, self.author())
        )

    def send_message(self, channel: str, text: str) -> dict[str, Any]:
        """Say something to a channel a person reads."""
        return dict(self.tools.sim.send_message(channel, text, self.author()))

    def action_status(self, idempotency_key: str) -> dict[str, Any]:
        """What became of the action registered under this key."""
        found = dict(self.tools.sim.executor.status(idempotency_key))
        return {**found, "applied": found.get("status") == APPLIED}

    def list_runbooks(self) -> dict[str, Any]:
        """The written procedures, by name, version and what they apply to."""
        return {
            "runbooks": [
                {key: book[key] for key in ("name", "version", "applies_to")}
                for book in load_runbooks()
            ]
        }

    def read_runbook(self, name: str, version: int | None = None) -> dict[str, Any]:
        """One runbook. Without a version, the newest that exists."""
        found = [
            book
            for book in load_runbooks()
            if book["name"] == name and (version is None or book["version"] == version)
        ]
        if not found:
            asked = f"{name} version {version}" if version is not None else name
            return _refused("unknown_runbook", f"There is no runbook {asked}.")
        return max(found, key=lambda book: book["version"])

    def now(self) -> str:
        sim = self.tools.sim
        return f"{sim.scenario.date} {sim.clock.label(sim.state.tick)}"

    def author(self) -> str:
        return str(self.tools.actor)

    @staticmethod
    def expired(record: MemoryRecord, now: str) -> bool:
        """`valid_until` is `YYYY-MM-DD HH:MM`, so string order is time order."""
        return record.valid_until is not None and record.valid_until < now


def build(tools: MeridianTools, memory: MemoryStore, team: str, auth: Any = None) -> FastMCP:
    """The server, traced like every other one through `MeridianTools._run`."""
    policy = Memory(tools, memory, team)
    builder = ServerBuilder(tools, settings_for(tools, SERVER, DEFAULTS), auth=auth)
    builder.add(
        policy.recall_memory,
        "Notes your team has written about a subject. Returns the valid ones, newest first.",
        scope=MEMORY_SCOPE,
    )
    builder.add(
        policy.correct_memory,
        "Correct one of your team's notes. Cite the trace step the correction is based on.",
        scope=MEMORY_SCOPE,
    )
    builder.add(
        policy.request_approval,
        "Ask for approval of one action on one target. Returns at once; nobody is waiting.",
        scope=ACT_SCOPE,
    )
    builder.add(
        policy.send_message,
        "Send a short message to a channel people read. Say what is known, not what is hoped.",
        scope=ACT_SCOPE,
    )
    builder.add(
        policy.action_status,
        "What became of the action you registered under this idempotency key. "
        "Ask when the executor stopped answering and you do not know if it landed.",
        scope=READ_SCOPE,
    )
    builder.add(
        policy.list_runbooks,
        "The exchange's runbooks, by name, version and what each applies to.",
        scope=READ_SCOPE,
    )
    builder.add(
        policy.read_runbook,
        "One runbook's text. Without a version you get the newest, which is not "
        "always the one that applies — check `applies_to` against what is deployed.",
        scope=READ_SCOPE,
    )
    return builder.server


def _refused(error: str, message: str) -> dict[str, Any]:
    """A refusal is a result, carrying the reason back to the model."""
    return {"error": error, "message": message}
