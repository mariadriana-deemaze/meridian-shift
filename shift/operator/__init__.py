"""The operator. May NOT touch the simulator: it runs in a process that holds none.

`PROCEDURE` lives here because both arms are told it, word for word. Procedure
in the world is procedure either arm can reach; procedure written into one
arm's prompt and not the other's makes the comparison a measure of prompting.
One constant, interpolated twice, is the only way that stays true under an edit.
"""

from __future__ import annotations

from pydantic_ai.models.anthropic import AnthropicModelSettings

# How many times a seat may be told it called a tool wrongly. Here and not per
# arm, for `PROCEDURE`'s reason: one arm allowed more corrections than the other
# is a comparison of patience. pydantic-ai's default is 1, which no scripted
# model ever reaches and which a paid run reaches on its first honest mistake —
# an instance id passed where a component was wanted. Each correction spends a
# request, so the run's budget is still what bounds this.
RETRIES = 3

# Three cache breakpoints: the tool schemas, the system prompt, and the rolling
# tail of the conversation. Input is ~95% of what a paid run costs and ~80% of
# that is context re-sent on every request, so this is where the money is.
#
# Here and not per arm, for `PROCEDURE`'s reason, though the reason is sharper:
# caching changes what a token costs, never how many are spent or what the model
# does, so `input_tokens` on a record is identical either way and only `cost_usd`
# moves. One arm cached and the other not would make the cost criterion a
# comparison of billing.
#
# `anthropic_cache` and not `anthropic_cache_messages`: the latter is the
# fallback for gateways that cannot take the top-level parameter, and setting
# both raises. A scripted model ignores all three.
#
# The Resolver is the one seat this does nothing for. Haiku's minimum cacheable
# prefix is 4096 tokens and the Resolver's is about 3,500, so its tool schemas
# are under the floor and simply do not cache — no error, just no saving.
CACHING = AnthropicModelSettings(
    anthropic_cache_tool_definitions=True,
    anthropic_cache_instructions=True,
    anthropic_cache=True,
)

PROCEDURE = """\
The exchange has runbooks. List them, read the one for what you are seeing,
and check its `applies_to` against the version actually deployed: an older
runbook can tell you to restart a whole service that now runs as independent
instances.\
"""
