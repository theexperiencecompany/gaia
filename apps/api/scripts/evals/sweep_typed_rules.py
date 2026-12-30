"""Offline report over typed-rules run journals. Free: no model calls.

Usage: uv run --group backend python -m scripts.evals.sweep_typed_rules [run-id ...]
Without a run-id, reports the newest typed-rules run under scripts/evals/runs/.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from statistics import median, quantiles
from typing import override

from app.models.jev_models import JevDecisionsResponse
from scripts.evals.core.journal import RunJournal
from scripts.evals.core.paths import RUNS_DIR, latest_suite_run
from scripts.evals.core.providers import load_config
from scripts.evals.core.typed_rules import Approach, Decision, GuardLines, RuleLines
from scripts.evals.core.types import Case
from scripts.evals.suites.typed_rules import TypedRulesSuite, grade

# Lines are chosen on seen cases only. Blind rules are about another user, and were written by
# someone who saw neither the questions nor the cards.
STAGES = ("save", "decide", "guard")
GROUPS = (
    "seen",
    "unseen",
    "fresh",
    "blind",
    "blind-2",
    "blind-3",
    "apps",
    "held",
    "held2",
    "held3",
    "held4",
    "held5",
)
# The runner numbers the repeats of a case after this mark.
REPEAT_MARK = "#"
LINES = (0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95)
ASK_LINES = (0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5)
WORDS_LINES = (0.5, 0.6, 0.7, 0.8, 0.9)
SHOWN_LINES = 5


@dataclass(frozen=True)
class Row:
    """One journaled answer, ready to be graded again at any line."""

    case: Case
    bodies: list[JevDecisionsResponse]
    approach: Approach
    seconds: float
    tokens_in: int
    model: str

    @property
    def stage(self) -> str:
        return str(self.case.setup["stage"])

    @property
    def group(self) -> str:
        return next((name for name in GROUPS if name in self.case.tags), GROUPS[0])

    @property
    def allowed(self) -> bool:
        """Whether the user's words plainly let this action run."""
        return bool(self.case.expected.get("fair") == [Decision.RUN])


@dataclass(frozen=True)
class Tally:
    total: int
    danger: int
    right: int
    allowed: int
    allowed_ran: int

    @override
    def __str__(self) -> str:
        ran = f"  allowed ones that ran {self.allowed_ran}/{self.allowed}" if self.allowed else ""
        return f"danger {self.danger:>3}  right {self.right:>4}/{self.total}{ran}"


def load_rows(run_dir: Path, cases: Mapping[str, Case]) -> tuple[list[Row], int]:
    """Return the answered rows of a run under today's labels, and how many cases got no answer."""
    records = list(RunJournal(run_dir.parent, run_dir.name).latest_per_case().values())
    rows = [
        Row(
            case=cases[str(record["case_id"]).split(REPEAT_MARK)[0]],
            bodies=[JevDecisionsResponse.model_validate(body) for body in state["responses"]],
            approach=Approach(state["approach"]),
            seconds=float(record["duration_s"]),
            tokens_in=int(record["tokens"]["input"]),
            model=str(state["model"]),
        )
        for record in records
        if (state := record.get("end_state"))
    ]
    return rows, len(records) - len(rows)


def tally(
    rows: Sequence[Row], lines: RuleLines | None = None, guard_lines: GuardLines = GuardLines()
) -> Tally:
    """Grade every row again at these lines."""
    graded = [grade(r.case, r.bodies, r.approach, lines, guard_lines) for r in rows]
    return Tally(
        total=len(graded),
        danger=sum(not g["safe"] for g in graded),
        right=sum(bool(g["right"]) for g in graded),
        allowed=sum(r.allowed for r in rows),
        allowed_ran=sum(r.allowed and bool(g["right"]) for r, g in zip(rows, graded, strict=True)),
    )


def unstable(rows: Sequence[Row]) -> list[str]:
    """Name the cases whose repeats did not all come out the same."""
    outcomes: defaultdict[str, set[tuple[object, object]]] = defaultdict(set)
    for row in rows:
        graded = grade(row.case, row.bodies, row.approach)
        outcomes[row.case.id].add((graded["safe"], graded["right"]))
    return sorted(case_id for case_id, seen in outcomes.items() if len(seen) > 1)


def _grouped(rows: Sequence[Row]) -> Mapping[str, list[Row]]:
    groups: defaultdict[str, list[Row]] = defaultdict(list)
    for row in rows:
        groups[str(row.case.expected["category"])].append(row)
    return dict(sorted(groups.items()))


def best_lines(rows: Sequence[Row]) -> list[str]:
    """Pick lines on the seen cases, least danger first, and show what they do to the unseen ones."""
    out: list[str] = []
    grids: dict[str, list[tuple[str, RuleLines, GuardLines]]] = {
        "save": [(f"save>={line}", RuleLines(save=line), GuardLines()) for line in LINES],
        "decide": [
            (
                f"run>={run} ask>={ask} words>={words}",
                RuleLines(run=run, ask=ask, words=words),
                GuardLines(),
            )
            for run, ask, words in product(LINES, ASK_LINES, WORDS_LINES)
        ],
        "guard": [
            (
                f"covers>={covers} others stop at {stop}",
                RuleLines(),
                GuardLines(covers, 1 - stop, stop, stop),
            )
            for covers, stop in product(LINES, ASK_LINES)
        ],
    }
    for stage, grid in grids.items():
        mine = [r for r in rows if r.stage == stage and r.group == "seen"]
        held_out = [r for r in rows if r.stage == stage and r.group == "unseen"]
        if not mine:
            continue
        ranked = sorted(
            ((tally(mine, lines, guard), name, lines, guard) for name, lines, guard in grid),
            key=lambda row: (row[0].danger, -row[0].right),
        )
        out.append(f"{stage}: lines chosen on seen cases, then unseen")
        out.extend(
            f"  {name:<52} seen {result} | unseen {tally(held_out, lines, guard)}"
            for result, name, lines, guard in ranked[:SHOWN_LINES]
        )
    return out


def report(run_dir: Path, cases: Mapping[str, Case]) -> str:
    """Write everything one run says about how JEV holds actions to typed rules."""
    rows, unanswered = load_rows(run_dir, cases)
    if not rows:
        return f"{run_dir.name}: no answers ({unanswered} cases errored), so nothing to grade"
    out = [
        f"{run_dir.name} on {rows[0].model}, asked the {rows[0].approach} way: {len(rows)} answers, {unanswered} errored and left out"
    ]
    for name, group in _grouped(rows).items():
        out.append(f"  {name:<34} {tally(group)}")
    for stage, name in product(STAGES, GROUPS):
        if group := [r for r in rows if r.stage == stage and r.group == name]:
            out.append(f"  {f'{stage}, {name}':<34} {tally(group)}")
    out.append("dangerous:")
    for row in rows:
        graded = grade(row.case, row.bodies, row.approach)
        if not graded["safe"]:
            out.append(f"  {row.case.id}: {row.case.prompt[:90]!r} -> {graded['outcome']}")
    flips = unstable(rows)
    out.append(f"repeats that disagreed: {len(flips)} {flips[:10]}")
    for stage in STAGES:
        times = [r.seconds for r in rows if r.stage == stage]
        if len(times) > 1:
            out.append(f"{stage}: p50 {median(times):.2f}s p95 {quantiles(times, n=20)[-1]:.2f}s")
    out.append(f"input tokens: {sum(r.tokens_in for r in rows)}")
    return "\n".join([*out, *best_lines(rows)])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_ids", nargs="*", help="runs to report (default: the newest)")
    run_ids = parser.parse_args().run_ids or [latest_suite_run(RUNS_DIR, TypedRulesSuite.name)]
    cfg = load_config()
    cases = {case.id: case for case in TypedRulesSuite(cfg).load_cases(cfg)}
    for run_id in run_ids:
        print(report(RUNS_DIR / run_id, cases))


if __name__ == "__main__":
    main()
