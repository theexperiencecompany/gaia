"""A checkout whose download stalls fails in seconds, so its built-in retry runs."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

import yaml

WORKFLOWS = Path(__file__).resolve().parents[3] / ".github" / "workflows"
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
