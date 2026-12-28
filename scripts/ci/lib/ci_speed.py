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
# Collapses sharded matrix names like `web-e2e-screen (1/3)` -> `web-e2e-screen (max shard)`
# so one regression opens one issue instead of N identical shard issues (#2891-#2893).
_SHARD_SUFFIX = re.compile(r"\s*\(\d+/\d+\)$")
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
    f"{QUEUE}: web-build / cf-build": 4.5 * 60,
    f"{QUEUE}: web-screens (max shard)": 5 * 60,
    f"{QUEUE}: web-e2e-screen (max shard)": 3.5 * 60,
    f"{QUEUE}: bot-harness-e2e (max shard)": 3.5 * 60,
    f"{QUEUE}: ts-build-test": 3.5 * 60,
    f"{QUEUE}: verify-ts": 3 * 60,
    f"{QUEUE}: test-harness": 2.5 * 60,
    f"{QUEUE}: lint-python": 3 * 60,
    f"{PR}: detect": 65,
    f"{PR}: test-harness": 2.5 * 60,
    f"{PR}: lint-python": 3 * 60,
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
    """Collapse `foo (1/3)` shard suffixes to `foo (max shard)` so one regression opens one issue."""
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
