"""ci_speed.py — which CI and deploy steps got slower, and what to say about them, behind speed.py.

A step is slower when its last STREAK runs each took RATIO times its usual time and
MIN_SECONDS more, or passed its limit in BUDGET_SECONDS. Replayed over 120 runs of December 2026 that is about 3 alerts a day,
all real; one slow machine never makes one.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
import re
from statistics import median
from typing import TypedDict

RATIO = 1.4
MIN_SECONDS = 45
STREAK = 3
BASELINE_RUNS = 15
# Fewer earlier runs than this say nothing about what is usual.
MIN_BASELINE_RUNS = 8
RUNS_NEEDED = STREAK + BASELINE_RUNS
# Back within this of the usual time, a step has recovered.
RECOVERED_RATIO = 1.15
RECOVERED_SECONDS = 15

WHOLE_RUN = "the whole run"
RUNNER_TIME = "total runner time"
MAX_QUEUE_WAIT = "max queue wait"
SETUP_TIME = "total setup time"
QUEUE = "merge queue"
DEPLOY = "deploy"
PR = "pull request"
SCREENS = "web-screens"
# Collapses sharded matrix names like `web-e2e-screen (1/3)` -> `web-e2e-screen (max shard)`
# so one regression opens one issue instead of N identical shard issues (#2891-#2893).
_SHARD_SUFFIX = re.compile(r"\s*\(\d+/\d+\)$")
_PYTHON_SLICE = re.compile(r"^test-python \(.+\)$")
_MUTATION_SHARD = re.compile(r"^mutation \(.+\)$")
_DESKTOP_OS = re.compile(r"^desktop-build / .+$")
# From the first `mise pr:ship` of a PR to its merge: the wait a person feels, the time in line
# and every retest included, which no run's own duration shows.
SHIPPED_TO_MERGED = f"{DEPLOY}: a PR, from shipped to merged"
# What these may take, by step key. A slow creep never beats its own recent runs, so it needs a
# fixed line. Ratcheted by scripts/ci/baselines.py: raising any ceiling requires founder approval.
BUDGET_SECONDS: Mapping[str, float] = {
    f"{QUEUE}: {WHOLE_RUN}": 6.5 * 60,
    f"{QUEUE}: {RUNNER_TIME}": 95 * 60,
    f"{QUEUE}: {MAX_QUEUE_WAIT}": 60,
    f"{QUEUE}: {SETUP_TIME}": 24 * 60,
    f"{PR}: {WHOLE_RUN}": 3.5 * 60,
    f"{PR}: {RUNNER_TIME}": 14 * 60,
    f"{PR}: {MAX_QUEUE_WAIT}": 45,
    f"{DEPLOY}: {WHOLE_RUN}": 12 * 60,
    f"{DEPLOY}: {RUNNER_TIME}": 36 * 60,
    SHIPPED_TO_MERGED: 20 * 60,
    # Critical-path job ceilings (prevent slow creep across every major lane).
    f"{QUEUE}: detect": 65,
    f"{QUEUE}: lint-node": 3 * 60,
    f"{QUEUE}: lint-python": 3 * 60,
    f"{QUEUE}: lint-mixed": 3.5 * 60,
    f"{QUEUE}: verify-ci-pipeline": 4.5 * 60,
    f"{QUEUE}: test-harness": 2.5 * 60,
    f"{QUEUE}: test-harness-tools": 2.5 * 60,
    f"{QUEUE}: ts-build-test": 3.5 * 60,
    f"{QUEUE}: verify-ts": 3 * 60,
    f"{QUEUE}: web-test": 4 * 60,
    f"{QUEUE}: scan": 3.5 * 60,
    f"{QUEUE}: test-python (max slice)": 4.5 * 60,
    f"{QUEUE}: docker-image": 2.5 * 60,
    f"{QUEUE}: mutation (max shard)": 6 * 60,
    f"{QUEUE}: web-build / cf-build": 4.5 * 60,
    f"{QUEUE}: desktop-build (max os)": 4 * 60,
    f"{QUEUE}: selfhost-e2e / Self-host end to end (gaia up + e2e)": 6 * 60,
    f"{QUEUE}: web-screens (max shard)": 5 * 60,
    f"{QUEUE}: web-e2e-screen (max shard)": 3.5 * 60,
    f"{QUEUE}: web-perf": 5 * 60,
    f"{QUEUE}: bot-harness-e2e (max shard)": 3.5 * 60,
    f"{QUEUE}: e2e-agentic / e2e (web)": 4.5 * 60,
    f"{PR}: detect": 65,
    f"{PR}: lint-node": 3 * 60,
    f"{PR}: lint-python": 3 * 60,
    f"{PR}: lint-mixed": 3.5 * 60,
    f"{PR}: verify-contracts": 2 * 60,
    f"{PR}: test-harness": 2.5 * 60,
    f"{PR}: test-harness-tools": 2.5 * 60,
    # Async post-merge/daily visual diff workflow ceilings.
    f"{SCREENS}: {WHOLE_RUN}": 8 * 60,
    f"{SCREENS}: Build web bundle once": 4 * 60,
    f"{SCREENS}: screens (max shard)": 5 * 60,
    # These take as long as the change makes them. Limits are well above healthy runs.
    f"{QUEUE}: verify-contracts / Run this job's checks through nx": 6 * 60,
    f"{QUEUE}: verify-python / Run this job's checks through nx": 6 * 60,
    f"{DEPLOY}: build-images / docker-apps (voice-agent) / Build and push the image": 4 * 60,
}

ISSUE_LABEL = "ci-slower"
TITLE_PREFIX = "slower: "
LANDED_HEADING = "Landed between the two:"
_MARKER = re.compile(r"<!-- ci-speed (\{.*?\}) -->")


@dataclass(frozen=True)
class Run:
    """One green run: seconds by step, and by "the whole run"."""

    url: str
    sha: str
    seconds: Mapping[str, float]


@dataclass(frozen=True)
class Slowdown:
    """A step that got slower: its usual and present seconds, and the runs around the change."""

    key: str
    usual: float
    now: float
    # None when every run compared was slow already.
    last_normal: Run | None
    first_slow: Run


class Recorded(TypedDict):
    """The numbers an issue carries, read back to tell when the step recovers."""

    usual: float
    now: float


def normalize_job_name(job: str) -> str:
    """Collapse matrix/shard job names to one series so one regression opens one issue."""
    if _PYTHON_SLICE.match(job):
        return "test-python (max slice)"
    if _MUTATION_SHARD.match(job):
        return "mutation (max shard)"
    if _DESKTOP_OS.match(job):
        return "desktop-build (max os)"
    return _SHARD_SUFFIX.sub(" (max shard)", job)


def step_key(kind: str, job: str, step: str) -> str:
    return f"{kind}: {job} / {step}" if step else f"{kind}: {job}"


def _usual(values: Sequence[float]) -> float | None:
    earlier = values[:-STREAK][-BASELINE_RUNS:]
    return median(earlier) if len(earlier) >= MIN_BASELINE_RUNS else None


def _slow_since(values: Sequence[float], limit: float) -> int | None:
    """Return where the slow runs at the end begin; None when there are fewer than STREAK."""
    slow = 0
    while slow < len(values) and values[-slow - 1] > limit:
        slow += 1
    return len(values) - slow if slow >= STREAK else None


def slowdowns(runs: Sequence[Run], accepted: Mapping[str, float]) -> list[Slowdown]:
    """Return every step slower than usual, oldest run first; a step stands for the job it slows.

    accepted holds the seconds a person has called fine, by key.
    """
    found: list[Slowdown] = []
    for key in runs[-1].seconds if runs else ():
        timed = [run for run in runs if key in run.seconds]
        values = [run.seconds[key] for run in timed]
        if key in BUDGET_SECONDS:
            if len(values) < STREAK:
                continue
            # Hard budgets are owned in git (ratcheted by baselines.py) — closing an issue
            # as not_planned cannot silently raise a fixed budget ceiling.
            usual = BUDGET_SECONDS[key]
            limit = usual
        elif any(limited.startswith(f"{key} / ") for limited in BUDGET_SECONDS):
            # A job is as long as its limited step: that step's limit judges it.
            continue
        else:
            if len(values) <= STREAK:
                continue
            measured = _usual(values)
            if measured is None:
                continue
            usual = max(measured, accepted.get(key, 0.0))
            limit = max(usual * RATIO, usual + MIN_SECONDS)
        since = _slow_since(values, limit)
        if since is not None:
            before = timed[since - 1] if since else None
            found.append(Slowdown(key, usual, median(values[-STREAK:]), before, timed[since]))
    # An accepted step's extra time is its job's too.
    steps = {slow.key for slow in found} | accepted.keys()
    return [
        slow for slow in found if not any(other.startswith(f"{slow.key} / ") for other in steps)
    ]


def recovered(key: str, usual: float, runs: Sequence[Run]) -> bool:
    """Say whether the step is back to its usual time, or gone from every run."""
    values = [run.seconds[key] for run in runs if key in run.seconds]
    if not values:
        return True
    if key in BUDGET_SECONDS:
        # Compare against the current hard budget so tightening BUDGET_SECONDS never causes a false recovery.
        return max(values[-STREAK:]) <= BUDGET_SECONDS[key]
    return max(values[-STREAK:]) <= max(usual * RECOVERED_RATIO, usual + RECOVERED_SECONDS)


def duration(seconds: float) -> str:
    minutes, rest = divmod(round(seconds), 60)
    if not minutes:
        return f"{rest} s"
    return f"{minutes} min {rest} s" if rest else f"{minutes} min"


def issue_title(key: str) -> str:
    return f"{TITLE_PREFIX}{key}"


def issue_body(slow: Slowdown, landed: Sequence[str]) -> str:
    marker = json.dumps(Recorded(usual=slow.usual, now=slow.now))
    return "\n".join(
        [
            f"Usually {duration(slow.usual)}, now {duration(slow.now)}, in each of the last {STREAK} runs.",
            "",
            f"- Last normal run: {slow.last_normal.url if slow.last_normal else 'none of those compared'}",
            f"- First slow run: {slow.first_slow.url}",
            "",
            LANDED_HEADING,
            *(f"- {subject}" for subject in landed),
            "",
            "This closes itself when the step is back to its usual time. To accept the new time,"
            ' close it as "not planned".',
            "",
            f"<!-- ci-speed {marker} -->",
        ]
    )


def recorded(body: str) -> Recorded | None:
    """Read an issue's numbers back; None when a person removed them."""
    match = _MARKER.search(body)
    if match is None:
        return None
    numbers = json.loads(match[1])
    return Recorded(usual=float(numbers["usual"]), now=float(numbers["now"]))


def slower_message(found: Sequence[tuple[Slowdown, str, Sequence[str]]]) -> str:
    """Render the alert: each slowdown with its issue and what landed when it started."""
    lines = ["*CI got slower*"]
    for slow, issue_url, landed in found:
        lines.append(
            f"• {slow.key}: {duration(slow.usual)} before, {duration(slow.now)} now (<{issue_url}|issue>)"
        )
        lines += [f"    landed then: {subject}" for subject in landed]
    return "\n".join(lines)


def recovered_message(keys: Sequence[str]) -> str:
    return "\n".join(["*CI is back to its usual speed*", *(f"• {key}" for key in keys)])


@dataclass(frozen=True)
class TightenSuggestion:
    """A budget ceiling whose 7-day p90 sits far enough below the line to ratchet down."""

    key: str
    current: float
    p90: float
    suggested: float
    samples: int


# Auto-tighten triggers when 7-day p90 stays at least 20% and 30 s below the current ceiling.
TIGHTEN_MIN_SAMPLES = 8
TIGHTEN_HEADROOM_RATIO = 0.80
TIGHTEN_MIN_GAP_SECONDS = 30.0
TIGHTEN_MARGIN_MULTIPLIER = 1.25
TIGHTEN_STEP_SECONDS = 30.0


def percentile(values: Sequence[float], pct: float) -> float:
    """Return the nearest-rank percentile (0..100) of a non-empty sequence."""
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int((len(ordered) - 1) * pct / 100.0 + 0.5)))
    return ordered[index]


def _round_up_step(seconds: float, step: float = TIGHTEN_STEP_SECONDS) -> float:
    units = int(seconds // step)
    if units * step < seconds:
        units += 1
    return units * step


def tighten_suggestions(
    runs_by_kind: Mapping[str, Sequence[Run]], *, min_samples: int = TIGHTEN_MIN_SAMPLES
) -> list[TightenSuggestion]:
    """Identify BUDGET_SECONDS entries that can be safely ratcheted tighter from 7-day p90s."""
    suggestions: list[TightenSuggestion] = []
    for key, limit in BUDGET_SECONDS.items():
        kind, _, _ = key.partition(": ")
        kind_runs = runs_by_kind.get(kind, ())
        values = [run.seconds[key] for run in kind_runs if key in run.seconds]
        if len(values) < min_samples:
            continue
        p90 = percentile(values, 90)
        if p90 <= limit * TIGHTEN_HEADROOM_RATIO and (limit - p90) >= TIGHTEN_MIN_GAP_SECONDS:
            proposed = _round_up_step(max(p90 * TIGHTEN_MARGIN_MULTIPLIER, p90 + 15.0))
            if proposed < limit:
                suggestions.append(TightenSuggestion(key, limit, p90, proposed, len(values)))
    suggestions.sort(key=lambda s: s.current - s.suggested, reverse=True)
    return suggestions


def top_slowest_lanes(runs: Sequence[Run], kind: str, *, limit: int = 5) -> list[tuple[str, float]]:
    """Return the slowest job-level lanes by 7-day p90 for a given run kind."""
    prefix = f"{kind}: "
    excluded = {WHOLE_RUN, RUNNER_TIME, MAX_QUEUE_WAIT, SETUP_TIME}
    by_lane: dict[str, list[float]] = {}
    for run in runs:
        for key, seconds in run.seconds.items():
            if not key.startswith(prefix):
                continue
            rest = key.removeprefix(prefix)
            if " / " in rest and not rest.startswith(
                ("web-build /", "selfhost-e2e /", "e2e-agentic /")
            ):
                continue
            if rest in excluded:
                continue
            by_lane.setdefault(rest, []).append(seconds)
    ranked = [(lane, percentile(vals, 90)) for lane, vals in by_lane.items() if len(vals) >= 3]
    ranked.sort(key=lambda item: item[1], reverse=True)
    return ranked[:limit]


def weekly_scorecard_message(
    runs_by_kind: Mapping[str, Sequence[Run]],
    suggestions: Sequence[TightenSuggestion],
    *,
    days: int = 7,
) -> str:
    """Render the weekly CI speed scorecard and ceiling ratchet suggestions for Slack."""
    lines = [f"*Weekly CI Speed Scorecard (last {days} days)*"]
    total_runner_seconds = 0.0
    for kind, label in (
        (QUEUE, "Merge queue"),
        (PR, "PR push"),
        (DEPLOY, "Production deploy"),
        (SCREENS, "Visual diffs (async)"),
    ):
        runs = runs_by_kind.get(kind, ())
        whole_key = step_key(kind, WHOLE_RUN, "")
        runner_key = step_key(kind, RUNNER_TIME, "")
        whole = [r.seconds[whole_key] for r in runs if whole_key in r.seconds]
        total_runner_seconds += sum(r.seconds.get(runner_key, 0.0) for r in runs)
        if not whole:
            lines.append(f"• {label}: no green runs")
            continue
        p50 = percentile(whole, 50)
        p90 = percentile(whole, 90)
        budget = BUDGET_SECONDS.get(whole_key)
        ceiling = f" (ceiling {duration(budget)})" if budget is not None else ""
        lines.append(
            f"• {label}: p50 {duration(p50)}, p90 {duration(p90)} across {len(whole)} runs{ceiling}"
        )
    if total_runner_seconds > 0:
        lines.append(f"• Total runner time burned: {total_runner_seconds / 3600:.1f} hrs")
    if slowest := top_slowest_lanes(runs_by_kind.get(QUEUE, ()), QUEUE):
        lines.append("")
        lines.append(f"*Slowest merge-queue lanes ({days}-day p90)*")
        for lane, p90 in slowest:
            lines.append(f"• {lane}: {duration(p90)}")
    if suggestions:
        lines.append("")
        lines.append("*Ceilings ready to tighten (p90 ≥20% under budget)*")
        for s in suggestions[:6]:
            lines.append(
                f"• {s.key}: {duration(s.current)} -> {duration(s.suggested)} "
                f"(p90 {duration(s.p90)} over {s.samples} runs)"
            )
    return "\n".join(lines)
