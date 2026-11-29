"""The scope vocabulary, defined once."""

from __future__ import annotations

# Locked, and asserted by a test. `shift:read` is separate from `shift:act` on
# purpose: the Resolver needs the confirmation read that follows an action, and
# folding it into `shift:act` would make read access imply write access.
OPERATIONS_SCOPES = frozenset({"shift:mem", "shift:read", "shift:act"})

MEMORY = "shift:mem"
READ = "shift:read"
ACT = "shift:act"
