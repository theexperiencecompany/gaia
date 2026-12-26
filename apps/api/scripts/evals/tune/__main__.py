"""Tune the worker's text on recorded moments.

    uv run --group backend python -m scripts.evals.tune show    WIRE JOURNAL
    uv run --group backend python -m scripts.evals.tune judge   WIRE JOURNAL    # can the judge say wrong?
    uv run --group backend python -m scripts.evals.tune ablate  WIRE JOURNAL [--slots 'a|b+c']
    uv run --group backend python -m scripts.evals.tune evolve  WIRE JOURNAL --slots 'a|b' --rounds 4

WIRE is a recording of model requests (DUMP_WIRE), JOURNAL the same run's journal.jsonl.
"""

import argparse
import asyncio
from collections import Counter
import json
import os
from pathlib import Path

import httpx

from .moments import Action, Moment, load_moments
from .replay import Lab
from .search import ablate, evolve, split
from .slots import is_guarded, slots_of


async def _judge(lab: Lab, moments: list[Moment]) -> None:
    """Have each passing run's own step graded, and another job's step in its place."""
    plain: Counter[str] = Counter()
    swapped: Counter[str] = Counter()
    for here, there in zip(moments, moments[len(moments) // 2 :] + moments, strict=False):
        if here.case_id == there.case_id:
            continue
        # A trailing space keeps it from being waved through as the same step unread.
        own = await lab.grade(here, [Action(a.name, a.args + " ") for a in here.chosen])
        other = await lab.grade(here, there.chosen)
        plain[own.verdict] += 1
        swapped[other.verdict] += 1
        if own.verdict != "right":
            print(
                f"  {own.verdict}: {here.request[:60]} <- {here.chosen[0]!s:.90} :: {own.reason[:160]}"
            )
        if other.verdict == "right":
            print("  let through:", here.request[:70], "<-", [str(a)[:70] for a in there.chosen])
    print(f"its own step: {dict(plain)}\nanother job's step: {dict(swapped)}")


async def _main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["show", "judge", "ablate", "evolve"])
    parser.add_argument("wire", type=Path)
    parser.add_argument("journal", type=Path)
    parser.add_argument("--slots", default="")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("--per-case", type=int, default=2)
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--max-usd", type=float, default=0.5)
    parser.add_argument("--out", type=Path, default=Path("scripts/evals/runs/tune"))
    args = parser.parse_args()

    moments = load_moments(args.wire, args.journal)
    for moment in moments:
        moment.body["reasoning"] = {**moment.body["reasoning"], "effort": args.effort}
    search, held = split(moments, args.per_case)
    search, held = search[: args.limit], held[: args.limit]
    pieces = slots_of(moments[0].body)
    print(f"{len(moments)} moments; {len(search)} to search on, {len(held)} held out")
    if args.command == "show":
        for name, text in sorted(pieces.items(), key=lambda pair: -len(pair[1])):
            print(f"{len(text) // 4:6}  {'guarded  ' if is_guarded(name) else ''}{name}")
        return
    args.out.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(
        timeout=120, headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"}
    ) as client:
        lab = Lab(client, args.out, args.max_usd)
        chosen = [s for s in args.slots.split("|") if s]
        if args.command == "judge":
            await _judge(lab, search)
        elif args.command == "ablate":
            sections = [n for n in pieces if n.startswith("section:") and not is_guarded(n)]
            await ablate(lab, search, chosen or sections)
        else:
            best = await evolve(lab, search, held, chosen, args.rounds)
            (args.out / "best.json").write_text(json.dumps(dict(best.change), indent=1))
        print(f"spent ${lab.spent:.3f}")


if __name__ == "__main__":
    asyncio.run(_main())
