"""A checkout whose download stalls is cut off and tried again, instead of holding its job to the time limit."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
import re
from typing import Any

import yaml

WORKFLOWS = Path(__file__).resolve().parents[3] / ".github" / "workflows"
#: The workflows a merge batch runs, where one stalled job ejects every PR in the batch.
BATCH = ("ci.yml", "web-build.yml", "e2e-agentic.yml", "selfhost-e2e.yml", "desktop-pr-build.yml")
CALLED = re.compile(r"\./\.github/workflows/([\w-]+\.yml)")


def _reached_from(name: str, reached: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Load a workflow and every one it calls, by file name."""
    if name not in reached:
        reached[name] = yaml.safe_load((WORKFLOWS / name).read_text())
        for job in reached[name]["jobs"].values():
            if called := CALLED.fullmatch(job.get("uses", "")):
                _reached_from(called[1], reached)
    return reached


def test_every_checkout_of_a_ci_run_gives_up_on_a_stalled_download() -> None:
    """A called workflow gets none of its caller's env, so each one sets its own."""
    workflows = _reached_from("ci.yml", {})
    assert {"web-build.yml", "e2e-agentic.yml", "selfhost-e2e.yml"} <= workflows.keys()
    unbounded = [
        name
        for name, workflow in workflows.items()
        if not {"GIT_HTTP_LOW_SPEED_LIMIT", "GIT_HTTP_LOW_SPEED_TIME"}
        <= workflow.get("env", {}).keys()
    ]
    assert unbounded == []


def _steps(steps: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    for step in steps:
        yield from _steps(step["parallel"]) if "parallel" in step else (step,)


def test_every_checkout_of_a_merge_batch_is_cut_off_after_a_minute_and_tried_again() -> None:
    """Git's own limits missed three stalls on 29 December: each sat in git fetch until its job's time limit."""
    once = []
    for name in BATCH:
        for job_name, job in yaml.safe_load((WORKFLOWS / name).read_text())["jobs"].items():
            checkouts = [
                step
                for step in _steps(job.get("steps", []))
                if str(step.get("uses", "")).startswith("actions/checkout@")
            ]
            if not checkouts:
                continue
            first, *rest = checkouts
            bounded = {"id": "checkout", "timeout-minutes": 1, "continue-on-error": True}
            again = {"uses": first["uses"], "if": "steps.checkout.outcome == 'failure'"}
            if not (
                bounded.items() <= first.items()
                and len(rest) == 1
                and rest[0] == {**again, "with": first["with"]}
            ):
                once.append(f"{name}:{job_name}")
    assert once == []
