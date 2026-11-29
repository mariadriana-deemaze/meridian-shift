"""The operator. May NOT touch the simulator: it runs in a process that holds none."""

from __future__ import annotations

from pydantic_ai.models.anthropic import AnthropicModelSettings

# How many times a seat may be told it called a tool wrongly. Here and not
# per arm, for `PROCEDURE`'s reason: one arm allowed more corrections is a
# comparison of patience. pydantic-ai's default of 1 is reached on a real
# model's first honest mistake. Each correction spends a request.
RETRIES = 3

# Three cache breakpoints: tool schemas, system prompt, and the rolling tail
# of the conversation. Input is ~95% of what a paid run costs.
#
# Here and not per arm: caching changes what a token costs, never how many are
# spent, so `input_tokens` is identical either way and only `cost_usd` moves.
# One arm cached and the other not would compare billing.
#
# `anthropic_cache` and not `anthropic_cache_messages`, which is the gateway
# fallback and raises if both are set. The Resolver's prefix is under Haiku's
# 4096-token floor, so it caches nothing.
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
