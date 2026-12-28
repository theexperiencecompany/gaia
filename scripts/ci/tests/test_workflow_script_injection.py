"""No workflow or composite step builds its script from a value someone else can write.

GitHub pastes an expression into the script text before the shell parses it, so a
tag, branch name or dispatch input holding shell syntax runs as code, with the
job's secrets. The same value passed through the step's env stays data.
"""

from __future__ import annotations

from pathlib import Path
import re

from doc_shape import job_steps, mapping
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
STEP_FILES = sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")) + sorted(
    (REPO_ROOT / ".github" / "actions").glob("*/action.yml")
)

EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}", re.S)
# Values the workflow file or GitHub itself fixes, whoever triggers the run.
FIXED_VALUE = re.compile(
    r"matrix\.[\w-]+|strategy\.[\w-]+|job\.status|github\.(sha|run_id|run_attempt)"
    r"|steps\.[\w-]+\.(outcome|conclusion)"
)


def injectable(script: str) -> list[str]:
    """Return the expressions in a script that are not a bare fixed value."""
    return [
        expression.strip()
        for expression in EXPRESSION.findall(script)
        if not FIXED_VALUE.fullmatch(expression.strip())
    ]


@pytest.mark.parametrize("path", STEP_FILES, ids=lambda p: str(p.relative_to(REPO_ROOT)))
def test_no_step_builds_its_script_from_an_outside_value(path: Path) -> None:
    doc = mapping(yaml.safe_load(path.read_text()))
    jobs = {"composite": doc["runs"]} if "runs" in doc else mapping(doc["jobs"])
    failures = [
        f"{job_name} / {step.get('name') or step.get('id')}: {expression}"
        for job_name, job in jobs.items()
        for step in job_steps(job)
        for script in (step.get("run"), step.get("shell"), (step.get("with") or {}).get("script"))
        for expression in injectable(script or "")
    ]
    assert not failures, (
        "Pass the value through the step's `env:` and read it as a quoted shell variable:\n  "
        + "\n  ".join(failures)
    )


@pytest.mark.parametrize(
    "expression",
    [
        "github.event.release.tag_name || inputs.tag",
        "github['head_ref']",
        "github.ref_name",
        "steps.tag.outputs.tag",
        "matrix.target || inputs.tag",
    ],
)
def test_an_outside_value_is_caught(expression: str) -> None:
    assert injectable(f'TAG="${{{{ {expression} }}}}"') == [expression]


@pytest.mark.parametrize(
    "expression", ["matrix.target", "strategy.job-total", "job.status", "steps.sync.outcome"]
)
def test_a_fixed_value_passes(expression: str) -> None:
    assert not injectable(f"echo ${{{{ {expression} }}}}")
