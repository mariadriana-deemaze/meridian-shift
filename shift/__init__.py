"""Meridian Shift: the service layer around the given simulator.

`world/` may touch the simulator. `operator/`, `ui/` and `evaluate/` may not,
and `tests/test_boundaries.py` enforces that rather than asking for it.
"""

# The milestone marker. Bumped by the last commit of each phase, so
# `git log -p -- shift/__init__.py` is the whole answer to the brief's
# "versões dos marcos". Every run record stamps it beside the commit sha.
MILESTONE = "m1-first-line"
