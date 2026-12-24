"""Every CI job has a tight time cap, so a change that makes one slow fails instead of creeping in."""

from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[3] / ".github" / "workflows"
# The workflows a merge batch runs.
CHECKED = ("ci.yml", "web-build.yml", "e2e-agentic.yml", "selfhost-e2e.yml", "desktop-pr-build.yml")
MAX_MINUTES = 20
# Longer on purpose, and why.
LONGER = {
    "obscura-bin": 60,  # a cold browser build takes tens of minutes; advisory
    "test-mutation": 35,  # its plan already budgets every shard
    "selfhost-e2e": 28,  # builds every image; 14 min at worst, 18 with cold caches
}
HOW_TO_FIX = (
    "make the job faster instead of raising its cap. Usual causes: a test that sleeps or starts "
    "its own service, a second install, a whole-repo scan for one file"
)


def _capped_jobs() -> list[tuple[str, object]]:
    return [
        (name, job.get("timeout-minutes"))
        for workflow in CHECKED
        for name, job in yaml.safe_load((WORKFLOWS / workflow).read_text())["jobs"].items()
        # A job that calls another workflow takes its caps from there.
        if "uses" not in job
    ]


@pytest.mark.parametrize(("job", "minutes"), [pytest.param(*j, id=j[0]) for j in _capped_jobs()])
def test_no_job_may_take_longer_than_its_limit(job: str, minutes: object) -> None:
    if isinstance(minutes, str):
        assert "timeout_minutes" in minutes, f"{job}: a cap read from test-slices.json, or a number"
        return
    limit = LONGER.get(job, MAX_MINUTES)
    assert isinstance(minutes, int), f"{job} has no timeout-minutes, so it may run for 6 hours"
    assert minutes <= limit, f"{job} may take {minutes} min, the limit is {limit}: {HOW_TO_FIX}"


def test_no_test_slice_may_take_longer_than_its_limit() -> None:
    slices = yaml.safe_load(
        (WORKFLOWS.parents[1] / "scripts" / "ci" / "lib" / "test-slices.json").read_text()
    )["slices"]

    # The browser slice is advisory and drives real pages.
    over = {s["name"] for s in slices if int(s["timeout_minutes"]) > MAX_MINUTES} - {"browser"}

    assert not over, f"{sorted(over)}: {HOW_TO_FIX}"
