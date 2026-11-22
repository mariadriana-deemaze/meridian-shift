"""The package boundaries `shift/__init__.py` claims, enforced rather than asked for.

`world/` may touch the simulator. `operator/`, `ui/` and `evaluate/` may not —
because in the deployed topology they are a different process, and an import
that works here would be an `ImportError` there. Nothing stops someone adding
one, which is why this file exists.

Imports are read from the AST rather than matched in the text, so a module name
inside a docstring or a comment cannot pass or fail a test about what the code
imports.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SHIFT = Path(__file__).resolve().parents[1] / "shift"

# The simulator proper: state, the clock, the tools that mutate it, and the
# evaluator. An operator holding any of these is an operator that scored its
# own run or moved the world's clock.
SIMULATOR = frozenset(
    {
        "meridian.simulator",
        "meridian.tools",
        "meridian.evaluate",
        "meridian.scenarios",
        "meridian.memory",
        "meridian.actions",
        "meridian.signals",
        "meridian.model",
        "meridian.rules",
        "meridian.clock",
        "meridian.faults",
        "meridian.mcp_servers",
    }
)

# Two names that are not the simulator and are needed on both sides of the
# hop: `IncidentDeps` is the shape the harness contract passes around, and
# `security` is a frozen request plus one pure function over it.
ALLOWED = frozenset({"meridian.agent_runtime", "meridian.security"})

# `duty/` is the runner and is deliberately not on the list: offline it owns
# the simulator in this process, which is the whole point of the free path.
FENCED = ("operator", "ui", "evaluate")


def modules(package: str) -> list[Path]:
    return sorted(
        path for path in (SHIFT / package).rglob("*.py") if "__pycache__" not in path.parts
    )


def imported(path: Path) -> set[str]:
    """Every module this file imports, by dotted name, at any nesting depth."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module)
    return found


def roots(names: set[str]) -> set[str]:
    """`meridian.mcp_servers.tickets` counted as `meridian.mcp_servers`."""
    out = set()
    for name in names:
        parts = name.split(".")
        out.update({".".join(parts[: depth + 1]) for depth in range(len(parts))})
    return out


@pytest.mark.parametrize("package", FENCED)
def test_the_fenced_packages_do_not_import_the_simulator(package: str) -> None:
    for path in modules(package):
        reached = roots(imported(path)) & SIMULATOR
        assert not reached, f"{path.relative_to(SHIFT.parent)} imports {sorted(reached)}"


def test_the_world_is_the_one_package_that_may() -> None:
    """Stated as a positive so the rule above cannot be satisfied by a world
    that stopped reaching the simulator too."""
    reached: set[str] = set()
    for path in modules("world"):
        reached |= roots(imported(path)) & SIMULATOR
    assert reached


def test_only_two_meridian_names_cross_the_fence() -> None:
    """The exceptions are enumerated, so a third one is a decision somebody
    makes on purpose rather than an import that slipped in."""
    for package in FENCED:
        for path in modules(package):
            crossing = {name for name in roots(imported(path)) if name.startswith("meridian")}
            assert crossing <= ALLOWED | {"meridian"}, f"{path.name}: {sorted(crossing - ALLOWED)}"


def test_the_feed_projection_holds_no_streamlit() -> None:
    """The projection is where the bugs are, and it is tested headlessly. An
    import of Streamlit here would make that impossible without a browser."""
    assert "streamlit" not in roots(imported(SHIFT / "ui" / "feed.py"))


def test_the_record_holds_nothing_but_serialisation() -> None:
    """A record is read by a process with no world and no UI. Anything it
    imports has to be installed wherever it is read."""
    assert roots(imported(SHIFT / "duty" / "record.py")) <= {
        "__future__",
        "json",
        "dataclasses",
        "typing",
    }
