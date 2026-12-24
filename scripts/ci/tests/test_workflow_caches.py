"""Who may save a cache, and that no job sets uv up twice.

The repo has 10 GB of cache. Every open PR and merge batch saved its own copy of what master
had, 12.3 GB on 2026-12-24, so GitHub evicted entries that were still in use.
"""

from __future__ import annotations

from pathlib import Path

from doc_shape import mapping, sequence
import pytest
import yaml

GITHUB = Path(__file__).resolve().parents[3] / ".github"
MASTER = "github.ref == 'refs/heads/master'"
# Small, and only read back by the branch that wrote them.
BRANCH_OWN = {"Cache the run's timing history"}
SETUP_UV = "./.github/actions/setup-uv"
TEST_ENV = "./.github/actions/setup-python-test-env"


def _steps(raw: object) -> list[dict[str, object]]:
    found: list[dict[str, object]] = []
    for step in sequence(raw) if raw else []:
        entry = mapping(step)
        nested = entry.get("parallel")
        found += _steps(nested) if nested else [entry]
    return found


def _composite(name: str) -> list[dict[str, object]]:
    doc = mapping(yaml.safe_load((GITHUB / "actions" / name / "action.yml").read_text()))
    return _steps(mapping(doc["runs"])["steps"])


@pytest.mark.parametrize(
    "name", sorted(p.parent.name for p in (GITHUB / "actions").glob("*/action.yml"))
)
def test_a_composite_saves_a_cache_only_on_master(name: str) -> None:
    for step in _composite(name):
        action = str(step.get("uses", "")).split("@")[0]
        if action in ("actions/cache", "actions/cache/save"):
            assert MASTER in str(step.get("if", "")), step.get("name") or action
        if action == "astral-sh/setup-uv":
            assert MASTER in str(mapping(step["with"])["save-cache"])


def test_the_merge_queue_workflows_save_no_cache_of_their_own() -> None:
    for name in ("ci.yml", "web-build.yml", "e2e-agentic.yml", "selfhost-e2e.yml"):
        doc = mapping(yaml.safe_load((GITHUB / "workflows" / name).read_text()))
        for job in mapping(doc["jobs"]).values():
            for step in _steps(mapping(job).get("steps")):
                action = str(step.get("uses", "")).split("@")[0]
                if action in ("actions/cache", "actions/cache/save"):
                    assert step.get("name") in BRANCH_OWN, f"{name}: {step.get('name')}"


def test_no_job_sets_uv_up_twice() -> None:
    doc = mapping(yaml.safe_load((GITHUB / "workflows" / "ci.yml").read_text()))
    for name, job in mapping(doc["jobs"]).items():
        always = [s.get("uses") for s in _steps(mapping(job).get("steps")) if "if" not in s]
        assert not {SETUP_UV, TEST_ENV} <= set(always), f"{name}: setup-python-test-env does it"
