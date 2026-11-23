"""The scope vocabulary, defined once.

The vendor servers bring their own (`tickets:read` and so on) and the case
decides what it grants on them. `operations` is ours, so its scopes are ours
to name — and naming them in one place is what stops a second spelling
appearing in a case file and granting nothing.
"""

from __future__ import annotations

# Locked, and asserted by a test. `shift:read` is separate from `shift:act` on
# purpose: the Resolver needs the confirmation read that follows an action, and
# folding it into `shift:act` would make read access imply write access.
OPERATIONS_SCOPES = frozenset({"shift:mem", "shift:read", "shift:act"})

MEMORY = "shift:mem"
READ = "shift:read"
ACT = "shift:act"
