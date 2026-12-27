"""Who may save a cache, and structural CI speed invariants that prevent silent regressions.

The repo has 10 GB of cache. Every open PR and merge batch saved its own copy of what master
had, 12.3 GB on 2026-12-24, so GitHub evicted entries that were still in use.
"""

from __future__ import annotations

import json
from pathlib import Path

from doc_shape import mapping, sequence
import pytest
import yaml

GITHUB = Path(__file__).resolve().parents[3] / ".github"
SCRIPTS_CI = Path(__file__).resolve().parents[1]
MASTER = "github.ref == 'refs/heads/master'"
# Small, and only read back by the branch that wrote them.
BRANCH_OWN = {"Cache the run's timing history"}
SETUP_UV = "./.github/actions/setup-uv"
TEST_ENV = "./.github/actions/setup-python-test-env"
# Workflows that legitimately install the entire workspace (no `only-nx` or `filter`).
FULL_PNPM_INSTALL_JOBS = frozenset({"lint-node", "lint-mixed", "ts-build-test"})
# Only the memory slice needs the 1.3 GB ONNX embedding models.
MODEL_SLICES = frozenset({"integration-memory"})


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


def _all_workflows() -> list[tuple[str, dict[str, object]]]:
    return [
        (path.name, mapping(yaml.safe_load(path.read_text())))
        for path in sorted((GITHUB / "workflows").glob("*.yml"))
    ]


def _all_composites() -> list[tuple[str, list[dict[str, object]]]]:
    return [
        (p.parent.name, _composite(p.parent.name))
        for p in sorted((GITHUB / "actions").glob("*/action.yml"))
    ]


def _all_step_sources() -> list[tuple[str, list[dict[str, object]]]]:
    sources: list[tuple[str, list[dict[str, object]]]] = []
    for wf_name, doc in _all_workflows():
        for job_name, job in mapping(doc["jobs"]).items():
            sources.append((f"{wf_name}:{job_name}", _steps(mapping(job).get("steps"))))
    for action_name, steps in _all_composites():
        sources.append((f"actions/{action_name}", steps))
    return sources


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


def test_setup_go_saves_cache_only_on_master_or_disabled() -> None:
    """actions/setup-go defaults cache: true, which churned ~850 MB across gitea-mq/batch/* refs."""
    for wf_name, doc in _all_workflows():
        for job_name, job in mapping(doc["jobs"]).items():
            for step in _steps(mapping(job).get("steps")):
                action = str(step.get("uses", "")).split("@")[0]
                if action != "actions/setup-go":
                    continue
                with_cfg = mapping(step.get("with") or {})
                cache_val = with_cfg.get("cache")
                if cache_val is False:
                    continue
                if MASTER in str(cache_val or ""):
                    continue
                # publish-cli.yml runs only on release/master, never on PRs or batch branches.
                if wf_name == "publish-cli.yml":
                    continue
                pytest.fail(
                    f"{wf_name}:{job_name} uses actions/setup-go without `cache: false` or master-only cache"
                )


def test_full_history_checkouts_use_blobless_filter() -> None:
    """fetch-depth: 0 without filter: blob:none clones ~867 MB instead of ~36 MB."""
    for wf_name, doc in _all_workflows():
        for job_name, job in mapping(doc["jobs"]).items():
            for step in _steps(mapping(job).get("steps")):
                action = str(step.get("uses", "")).split("@")[0]
                if action != "actions/checkout":
                    continue
                with_cfg = mapping(step.get("with") or {})
                if str(with_cfg.get("fetch-depth", "")) == "0":
                    assert with_cfg.get("filter") == "blob:none", (
                        f"{wf_name}:{job_name} sets fetch-depth: 0 without filter: blob:none"
                    )


def test_docker_buildx_disables_post_job_cleanup() -> None:
    """Ephemeral runners are discarded after the job; buildx cleanup wastes 20-60s per image job."""
    for source, steps in _all_step_sources():
        for step in steps:
            action = str(step.get("uses", "")).split("@")[0]
            if action == "docker/setup-buildx-action":
                with_cfg = mapping(step.get("with") or {})
                assert with_cfg.get("cleanup") is False, (
                    f"{source} uses docker/setup-buildx-action without `cleanup: false`"
                )


def test_setup_node_never_enables_pnpm_gha_cache_and_keeps_tmpfs() -> None:
    """PNPM GHA cache slowed installs 20-35s and bloated cache >10 GB (#2566); tmpfs keeps installs fast."""
    action_text = (GITHUB / "actions" / "setup-node-pnpm" / "action.yml").read_text()
    assert "tmpfs" in action_text, "setup-node-pnpm must keep tmpfs mount for node_modules"
    assert "ELECTRON_SKIP_BINARY_DOWNLOAD" in action_text, (
        "setup-node-pnpm must keep ELECTRON_SKIP_BINARY_DOWNLOAD"
    )
    for source, steps in _all_step_sources():
        for step in steps:
            action = str(step.get("uses", "")).split("@")[0]
            if action == "actions/setup-node":
                with_cfg = mapping(step.get("with") or {})
                assert with_cfg.get("package-manager-cache") is False, (
                    f"{source} uses actions/setup-node without package-manager-cache: false"
                )


def test_ci_jobs_scope_their_pnpm_installs() -> None:
    """Only jobs that check the whole TS workspace may run an unfiltered setup-node-pnpm install."""
    doc = mapping(yaml.safe_load((GITHUB / "workflows" / "ci.yml").read_text()))
    for job_name, job in mapping(doc["jobs"]).items():
        if job_name in FULL_PNPM_INSTALL_JOBS:
            continue
        for step in _steps(mapping(job).get("steps")):
            if step.get("uses") != "./.github/actions/setup-node-pnpm":
                continue
            with_cfg = mapping(step.get("with") or {})
            assert with_cfg.get("only-nx") == "true" or with_cfg.get("filter"), (
                f"ci.yml:{job_name} runs an unfiltered setup-node-pnpm install; pass only-nx or filter"
            )


def test_python_slices_keep_models_and_services_scoped() -> None:
    """1.3 GB ONNX models belong only on memory slices; unit slices never boot test services."""
    slices = json.loads((SCRIPTS_CI / "lib" / "test-slices.json").read_text())["slices"]
    model_slices = {s["name"] for s in slices if s.get("models") == "true"}
    assert model_slices <= MODEL_SLICES, (
        f"unexpected slices loading 1.3 GB ONNX models: {sorted(model_slices - MODEL_SLICES)}"
    )
    unit_with_services = [
        s["name"] for s in slices if s.get("pool") == "unit" and s.get("services") == "true"
    ]
    assert not unit_with_services, f"unit slices must not boot services: {unit_with_services}"


def test_wait_steps_never_carry_if_and_match_background_steps() -> None:
    """GitHub Actions rejects `wait:` steps that carry `if:` (or target an unknown background id)."""
    for wf_name, doc in _all_workflows():
        for job_name, job in mapping(doc["jobs"]).items():
            bg_ids: set[str] = set()
            for step in _steps(mapping(job).get("steps")):
                if step.get("background") is True:
                    step_id = step.get("id")
                    assert isinstance(step_id, str) and step_id, (
                        f"{wf_name}:{job_name} has background: true step without id"
                    )
                    bg_ids.add(step_id)
                if "wait" in step:
                    assert "if" not in step, (
                        f"{wf_name}:{job_name} wait step {step['wait']!r} must not declare `if:` "
                        "(GitHub Actions rejects conditional wait steps; gate the background step instead)"
                    )
                    assert step["wait"] in bg_ids, (
                        f"{wf_name}:{job_name} waits on {step['wait']!r} with no preceding background step"
                    )


def test_nextjs_and_obscura_caches_never_thrash_the_10gb_pool() -> None:
    """restore-nextjs-cache must not key per run_id (300-800 MB/push), and build-obscura must save on master only."""
    for step in _composite("restore-nextjs-cache"):
        action = str(step.get("uses", "")).split("@")[0]
        if action in ("actions/cache", "actions/cache/save"):
            key = str(mapping(step.get("with") or {}).get("key", ""))
            assert "github.run_id" not in key, (
                "restore-nextjs-cache must use a daily bucket key, never github.run_id (evicts uv/fastembed/chromium)"
            )
    obscura_text = (GITHUB / "actions" / "build-obscura" / "action.yml").read_text()
    assert MASTER in obscura_text, (
        "build-obscura must guard GHA cache-to to master so PRs/batches do not thrash the 10 GB cache"
    )
