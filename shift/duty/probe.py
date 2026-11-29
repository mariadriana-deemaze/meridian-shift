"""Ask every model a paid day needs one cheap question, before the day asks."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from meridian.agent_runtime import default_model, require_api_key
from shift.operator.seats import LEAD, RESOLVER, TRIAGE, seat_models

BASELINE = "baseline"
HARNESS = "harness"
BOTH = "both"

PROMPT = "Reply with one word: ready."


def models_needed(arm: str = BOTH) -> dict[str, list[str]]:
    """Every distinct model the arm reaches, against what it drives.

    The Lead follows `SHIFT_MODEL` rather than `seat_models()[LEAD]`, because
    `_paid_model` hands `default_model()` to `build_agent`. Only Triage and the
    Resolver are read off the seat map.
    """
    driving: dict[str, list[str]] = {}
    top = default_model()
    if arm in (BASELINE, BOTH):
        driving.setdefault(top, []).append(BASELINE)
    if arm in (HARNESS, BOTH):
        driving.setdefault(top, []).append(LEAD)
        seats = seat_models()
        for seat in (TRIAGE, RESOLVER):
            driving.setdefault(seats[seat], []).append(seat)
    return driving


def ask(model: str, prompt: str = PROMPT) -> tuple[bool, str]:
    """One call, through the same stack a shift spends on."""
    from pydantic_ai import Agent

    require_api_key(model)
    try:
        result = Agent(model).run_sync(prompt)
    except Exception as error:
        return False, f"{type(error).__name__}: {error}"
    spent = result.usage
    return True, f"{spent.input_tokens} in, {spent.output_tokens} out"


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parse(argv)
    failed = 0
    for model, driven in sorted(models_needed(arguments.arm).items()):
        ok, detail = ask(model)
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {model}  ({', '.join(driven)})  {detail}")
    return 1 if failed else 0


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="shift.duty.probe", description=__doc__)
    parser.add_argument("--arm", choices=(BASELINE, BOTH, HARNESS), default=BOTH)
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
