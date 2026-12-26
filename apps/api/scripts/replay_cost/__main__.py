"""python -m scripts.replay_cost export|price: what recorded runs would have cost with a change.

export runs where the database is and writes shapes only, never text; price reads
that file and calls no model and no database.
"""

import argparse
import asyncio
from collections.abc import Callable, Coroutine
import importlib
from pathlib import Path
import sys

from app.agents.context.slots import PromptSlot
from app.constants.graphs import GraphName

from .replay import CapResults, Change, ShrinkSlot, Totals, replay
from .shapes import RUNS, Run

DEFAULT_DAYS = 7
DEFAULT_THREADS_PER_AGENT = 260


def _exporter() -> Callable[[int, int], Coroutine[object, object, list[Run]]]:
    """Load the database half on demand: importing it boots the app's settings, which price does not need."""
    return importlib.import_module(".export", __package__).export_runs


def _shrink(spec: str) -> ShrinkSlot:
    """Parse SLOT=FACTOR or SLOT=FACTOR@agent_name."""
    name, _, rest = spec.partition("=")
    factor, _, agent = rest.partition("@")
    return ShrinkSlot(PromptSlot[name.upper()], float(factor), GraphName(agent) if agent else None)


def _cap(spec: str) -> CapResults:
    return CapResults(int(spec))


def _percent(new: float, old: float) -> str:
    return f"{100 * (new / old - 1):+.1f}%" if old else "n/a"


def _sum(totals: dict[GraphName, Totals]) -> Totals:
    return Totals(
        calls=sum(t.calls for t in totals.values()),
        real_usd=sum(t.real_usd for t in totals.values()),
        replayed_usd=sum(t.replayed_usd for t in totals.values()),
        input_tokens=sum(t.input_tokens for t in totals.values()),
        real_cached_tokens=sum(t.real_cached_tokens for t in totals.values()),
        replayed_cached_tokens=sum(t.replayed_cached_tokens for t in totals.values()),
    )


def report(path: Path, changes: list[Change]) -> str:
    """Return the comparison with the real bill, then a line per agent with each change's difference."""
    # The path is the operator's own argument and the script has no access they lack.
    runs = RUNS.validate_json(path.read_bytes())  # NOSONAR pythonsecurity:S8707
    base = replay(runs)
    changed = [replay(runs, change) for change in changes]
    everything = _sum(base)
    if not everything.calls:
        return "No model calls in this export."
    lines = [
        f"replay ${everything.replayed_usd:.3f} vs real bill ${everything.real_usd:.3f} "
        f"({_percent(everything.replayed_usd, everything.real_usd)}); cached "
        f"{everything.replayed_cached_tokens / everything.input_tokens:.0%} replayed, "
        f"{everything.real_cached_tokens / everything.input_tokens:.0%} real"
    ]
    lines += [f"change {number}: {change}" for number, change in enumerate(changes, 1)]
    for agent, totals in [*sorted(base.items()), ("total", everything)]:
        line = f"{agent:16} {totals.calls:6} calls  real ${totals.real_usd:.3f}  replayed ${totals.replayed_usd:.3f}"
        for number, result in enumerate(changed, 1):
            after = _sum(result) if agent == "total" else result[GraphName(agent)]
            line += f"  [{number}] {_percent(after.replayed_usd, totals.replayed_usd)}"
        lines.append(line)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    """Run one subcommand."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="write the shapes of recent runs as JSON")
    export.add_argument("--days", type=int, default=DEFAULT_DAYS)
    export.add_argument(
        "--limit", type=int, default=DEFAULT_THREADS_PER_AGENT, help="threads per agent"
    )
    export.add_argument("--out", type=Path, help="default: stdout")
    price = commands.add_parser("price", help="replay an export and price changes against it")
    price.add_argument("file", type=Path)
    price.add_argument("--cap-results", dest="changes", action="append", type=_cap, metavar="CHARS")
    price.add_argument(
        "--shrink", dest="changes", action="append", type=_shrink, metavar="SLOT=FACTOR[@AGENT]"
    )
    args = parser.parse_args(argv)
    if args.command == "price":
        print(report(args.file, args.changes or []))
        return
    payload = RUNS.dump_json(asyncio.run(_exporter()(args.days, args.limit)))
    if args.out:
        args.out.write_bytes(payload)
    else:
        sys.stdout.buffer.write(payload)


if __name__ == "__main__":
    main()
