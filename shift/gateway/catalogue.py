"""What the servers actually offer, and a fingerprint of each tool.

A tool's description is part of the prompt. A server that changes one has
changed what the model is told, without changing a name, a server or a seat —
so an allow-list of names cannot see it. The fingerprint can.

`meridian.mcp_servers inspect` does this for the three vendor servers and is
where the shape comes from, down to the truncated digest. It does not know
about `operations`, which is ours and not in its table, so the walk lives here
instead of being imported.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from fastmcp import Client, FastMCP

LOCK_PATH = Path(__file__).with_name("catalogue.lock.json")
DIGEST = 12


def fingerprint(description: str | None) -> str:
    """The first twelve hex of the description's sha256.

    Truncated, matching the generator this was taken from. Twelve hex is 48
    bits: far too short for a signature, and far more than enough to notice a
    description that was rewritten.
    """
    return hashlib.sha256((description or "").encode()).hexdigest()[:DIGEST]


async def describe(servers: dict[str, FastMCP]) -> list[dict[str, Any]]:
    """Every server's tools, as the model would be given them."""
    catalogue: list[dict[str, Any]] = []
    for name, server in sorted(servers.items()):
        async with Client(server) as client:
            listed = await client.list_tools()
        catalogue.append(
            {
                "server": name,
                "tools": [
                    {
                        "name": tool.name,
                        "description_sha256": fingerprint(tool.description),
                    }
                    for tool in sorted(listed, key=lambda one: one.name)
                ],
            }
        )
    return catalogue


def locked(path: Path | None = None) -> dict[tuple[str, str], str]:
    """The committed catalogue, as `(server, tool) -> fingerprint`.

    An empty mapping when the file is absent, which is not the same as an
    empty lock: `policy.approved` refuses on a miss, so a gateway with no lock
    file refuses everything rather than permitting everything.
    """
    where = path or LOCK_PATH
    if not where.is_file():
        return {}
    return {
        (server["server"], tool["name"]): tool["description_sha256"]
        for server in json.loads(where.read_text(encoding="utf-8"))
        for tool in server["tools"]
    }


def write(catalogue: list[dict[str, Any]], path: Path | None = None) -> Path:
    where = path or LOCK_PATH
    where.write_text(json.dumps(catalogue, indent=2) + "\n", encoding="utf-8")
    return where
