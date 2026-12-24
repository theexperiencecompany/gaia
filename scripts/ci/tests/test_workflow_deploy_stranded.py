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
OLDER = "c" * 40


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


@pytest.mark.parametrize(
    ("tip", "shipped", "stranded"),
    [
        pytest.param(CANCELLED, OLDER, "true", id="newest and not deployed"),
        pytest.param(NEWER, OLDER, "false", id="a newer merge ships it"),
        pytest.param(CANCELLED, CANCELLED, "false", id="only a side job was cancelled"),
    ],
)
def test_only_a_merge_nothing_will_deploy_alerts(
    tmp_path: Path, tip: str, shipped: str, stranded: str
) -> None:
    gh = tmp_path / "gh"
    gh.write_text(f'#!/bin/sh\ncase "$2" in */tags/*) echo {shipped} ;; *) echo {tip} ;; esac\n')
    gh.chmod(0o755)
    out = tmp_path / "out"
    _bash(
        _step("changes.sh stranded")["run"],
        {
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "RUN_SHA": CANCELLED,
            "GITHUB_OUTPUT": str(out),
            "GITHUB_REPOSITORY": "o/r",
        },
    )
    assert out.read_text() == f"stranded={stranded}\n"
    assert _step("deploy.sh notify")["if"] == "steps.check.outputs.stranded == 'true'"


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
