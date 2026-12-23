"""deploy-stranded.yml: a cancelled master run whose commit is still the tip raises the alert.

The workflow's own two script lines run against a stubbed gh, rendered but never delivered.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

from doc_shape import mapping
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github" / "workflows" / "deploy-stranded.yml"
CANCELLED = "a" * 40
NEWER = "b" * 40


def _job() -> dict[str, object]:
    return mapping(mapping(yaml.safe_load(WORKFLOW.read_text())["jobs"])["deploy-stranded"])


def _step(text: str) -> dict[str, object]:
    steps = _job()["steps"]
    assert isinstance(steps, list)
    return next(mapping(s) for s in steps if text in str(mapping(s).get("run", "")))


def _bash(line: object, env: dict[str, str]) -> str:
    proc = subprocess.run(
        ["bash", "-c", str(line)],
        cwd=ROOT,
        env={"HOME": os.environ.get("HOME", "/tmp"), "PATH": os.environ["PATH"]} | env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


@pytest.mark.parametrize(("tip", "stale"), [(CANCELLED, "false"), (NEWER, "true")])
def test_only_a_cancelled_run_nothing_superseded_alerts(
    tmp_path: Path, tip: str, stale: str
) -> None:
    gh = tmp_path / "gh"
    gh.write_text(f"#!/bin/sh\necho {tip}\n")
    gh.chmod(0o755)
    out = tmp_path / "out"
    _bash(
        _step("deploy.sh freshness")["run"],
        {
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "RUN_SHA": CANCELLED,
            # What Actions sets for workflow_run: the tip, not the cancelled run's commit.
            "GITHUB_SHA": tip,
            "GITHUB_OUTPUT": str(out),
            "GITHUB_REPOSITORY": "o/r",
        },
    )
    assert f"stale={stale}" in out.read_text().splitlines()
    assert _step("deploy.sh notify")["if"] == "steps.freshness.outputs.stale == 'false'"


def test_the_message_renders_with_the_cancelled_runs_link() -> None:
    env = {
        k: str(v)
        for k, v in mapping(_step("deploy.sh notify")["env"]).items()
        if not str(v).startswith("${{")
    }
    link = "https://example.test/runs/1"
    message = _bash(_step("deploy.sh notify")["run"], env | {"RUN_LINK": link, "DRY_RUN": "true"})
    assert "the newest merge may not be live" in message
    assert link in message


def test_it_listens_to_cancelled_pushes_only() -> None:
    condition = str(_job()["if"])
    assert "workflow_run.conclusion == 'cancelled'" in condition
    assert "workflow_run.event == 'push'" in condition
