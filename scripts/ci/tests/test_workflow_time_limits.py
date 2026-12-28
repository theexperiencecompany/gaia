"""Every CI job has a tight time cap, so a change that makes one slow fails instead of creeping in."""

from pathlib import Path

from lib import ci_speed
import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[3] / ".github" / "workflows"
# The workflows a merge batch or visual audit runs: held to the tightest ceiling (MAX_MINUTES).
CHECKED = (
    "ci.yml",
    "web-build.yml",
    "e2e-agentic.yml",
    "selfhost-e2e.yml",
    "desktop-pr-build.yml",
    "web-screens.yml",
)
MAX_MINUTES = 20
# Deploy, release, and scheduled workflows must still declare explicit caps (no 6-hour defaults).
OTHER_WORKFLOW_MAX_MINUTES = 90
# Longer on purpose, and why. Ratcheted by scripts/ci/baselines.py: adding or raising needs founder approval.
LONGER = {
    "obscura-bin": 60,  # a cold browser build takes tens of minutes; advisory
    "test-mutation": 35,  # its plan already budgets every shard
    "selfhost-e2e": 18,  # builds every image; 4-5 min warm, headroom for cold layers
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


def _all_workflow_jobs() -> list[tuple[str, str, object]]:
    rows: list[tuple[str, str, object]] = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for name, job in yaml.safe_load(path.read_text())["jobs"].items():
            if "uses" not in job:
                rows.append((path.name, name, job.get("timeout-minutes")))
    return rows


@pytest.mark.parametrize(("job", "minutes"), [pytest.param(*j, id=j[0]) for j in _capped_jobs()])
def test_no_job_may_take_longer_than_its_limit(job: str, minutes: object) -> None:
    if isinstance(minutes, str):
        assert "timeout_minutes" in minutes, f"{job}: a cap read from test-slices.json, or a number"
        return
    limit = LONGER.get(job, MAX_MINUTES)
    assert isinstance(minutes, int), f"{job} has no timeout-minutes, so it may run for 6 hours"
    assert minutes <= limit, f"{job} may take {minutes} min, the limit is {limit}: {HOW_TO_FIX}"


@pytest.mark.parametrize(
    ("workflow", "job", "minutes"),
    [pytest.param(*row, id=f"{row[0]}:{row[1]}") for row in _all_workflow_jobs()],
)
def test_every_workflow_job_declares_a_timeout(workflow: str, job: str, minutes: object) -> None:
    if isinstance(minutes, str):
        assert "timeout_minutes" in minutes, (
            f"{workflow}:{job} dynamic timeout must read test-slices.json"
        )
        return
    assert isinstance(minutes, int), (
        f"{workflow}:{job} has no timeout-minutes, so GitHub defaults it to 6 hours"
    )
    assert minutes <= OTHER_WORKFLOW_MAX_MINUTES, (
        f"{workflow}:{job} timeout-minutes={minutes} exceeds {OTHER_WORKFLOW_MAX_MINUTES}"
    )


def test_no_test_slice_may_take_longer_than_its_limit() -> None:
    slices = yaml.safe_load(
        (WORKFLOWS.parents[1] / "scripts" / "ci" / "lib" / "test-slices.json").read_text()
    )["slices"]

    over = {s["name"] for s in slices if int(s["timeout_minutes"]) > MAX_MINUTES}

    assert not over, f"{sorted(over)}: {HOW_TO_FIX}"


# Bookkeeping jobs under quality-gate that only aggregate artifacts (~30s).
EXEMPT_FROM_SPEED_BUDGET = frozenset({"coverage"})
# Workflow job id -> prefix in ci_speed.BUDGET_SECONDS when matrix names differ from the job id.
BUDGET_PREFIX_OVERRIDES = {
    "test-mutation": "mutation",
}


def test_every_gated_ci_job_has_a_speed_budget() -> None:
    """Every job gated by quality-gate must declare a ratcheted ceiling in ci_speed.BUDGET_SECONDS."""
    ci_doc = yaml.safe_load((WORKFLOWS / "ci.yml").read_text())
    gated = ci_doc["jobs"]["quality-gate"]["needs"]
    queue_keys = [
        key.removeprefix(f"{ci_speed.QUEUE}: ")
        for key in ci_speed.BUDGET_SECONDS
        if key.startswith(f"{ci_speed.QUEUE}: ")
    ]
    missing = []
    for job in gated:
        if job in EXEMPT_FROM_SPEED_BUDGET:
            continue
        prefix = BUDGET_PREFIX_OVERRIDES.get(job, job)
        if not any(k == prefix or k.startswith((f"{prefix} ", f"{prefix} /")) for k in queue_keys):
            missing.append(job)
    assert not missing, (
        f"new or uncovered quality-gate job(s) missing from scripts/ci/lib/ci_speed.py BUDGET_SECONDS: "
        f"{missing}"
    )
