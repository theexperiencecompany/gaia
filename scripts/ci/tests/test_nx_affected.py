"""Pin which projects' tasks nx marks affected for each kind of change.

CI opens and closes whole lanes on this answer, so a wrong nx.json or
project.json input skips tests silently. uv.lock once selected voice-agent
alone, so a Python dependency bump skipped the API suites; pnpm-lock.yaml
selected every project, so a JS bump ran all five Python slices.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time

from doc_shape import mapping, sequence
from lib import nx_affected, only_checks
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
DETECT_TASK_GATE = re.compile(r"contains\(fromJSON\(needs\.detect\.outputs\.tasks\), '([\w:-]+)'\)")

PYTHON = {"api", "db-migration", "shared-python", "voice-agent"}
JS = {
    "@gaia/heroui-migration",
    "@gaia/web-review",
    "artifact-validate",
    "artifacts",
    "bot-discord",
    "bot-harness",
    "bot-imessage",
    "bot-slack",
    "bot-telegram",
    "bot-whatsapp",
    "bots-e2e",
    "browser-host-worker",
    "cli",
    "desktop",
    "mobile",
    "shared-typescript",
    "tests",
    "usercontent-worker",
    "verification-typescript",
    "wake-word",
    "web",
}

# Merged master commits: a range keeps the lockfile diff, which --files reduces to a whole-file change.
PNPM_OVERRIDES_BUMP = "97a05f7e7c"  # #1565: package.json overrides + pnpm-lock.yaml
UV_LOCK_BUMP = "d980793bca"  # #1564: pyproject.toml + uv.lock


# The code projects' own targets; the .github/jobs projects are pinned by test_workflow_nx_gates.
CODE_TARGETS = ("build", "lint", "test", "type-check")


def affected_tasks(*args: str) -> set[str]:
    return set(nx_affected.explain(list(CODE_TARGETS), list(args)))


def affected(*args: str) -> set[str]:
    return {task.split(":", 1)[0] for task in affected_tasks(*args)}


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("README.md", set()),
        ("package.json", JS),
        ("uv.lock", PYTHON),
        ("libs/shared/py/__init__.py", PYTHON),
        # shared-python's type check runs in the API's environment; db-migration installs the API package.
        ("apps/api/pyproject.toml", {"api", "db-migration", "shared-python"}),
        ("apps/api/app/main.py", {"api", "db-migration"}),
        ("apps/voice-agent/pyproject.toml", {"voice-agent"}),
    ],
)
def test_changed_file_selects_its_projects(path: str, expected: set[str]) -> None:
    assert affected(f"--files={path}") == expected


@pytest.mark.parametrize(
    ("commit", "expected"),
    [(PNPM_OVERRIDES_BUMP, JS), (UV_LOCK_BUMP, PYTHON)],
)
def test_dependency_bump_selects_one_language(commit: str, expected: set[str]) -> None:
    assert affected(f"--base={commit}^", f"--head={commit}") == expected


@pytest.mark.parametrize(
    ("path", "task"),
    [
        ("libs/shared/py/__init__.py", "api:test"),
        ("libs/shared/ts/src/index.ts", "web:test"),
    ],
)
def test_dependency_change_reaches_dependent_task(path: str, task: str) -> None:
    assert task in affected_tasks(f"--files={path}")


def test_exact_runs_groups_targets_only_when_they_run_on_the_same_projects() -> None:
    tasks = ["api:lint", "api:type-check", "web:lint", "web:type-check", "api:test", "ci:biome"]

    runs = nx_affected.exact_runs(tasks)

    # run-many runs every target on every project it names, so web:test must never appear.
    assert runs == [
        (["api"], ["test"]),
        (["api", "web"], ["lint", "type-check"]),
        (["ci"], ["biome"]),
    ]
    product = [f"{p}:{t}" for projects, targets in runs for p in projects for t in targets]
    assert sorted(product) == sorted(tasks)


def _run(tasks: list[str]) -> tuple[dict[str, nx_affected.TaskResult], list[str], bool]:
    results: dict[str, nx_affected.TaskResult] = {}
    order: list[str] = []

    def on_done(task: str, result: nx_affected.TaskResult) -> None:
        results[task] = result
        order.append(task)

    passed = nx_affected.run(tasks, 2, on_done)
    return results, order, passed


def test_run_hands_each_task_its_own_result_and_output() -> None:
    results, _, passed = _run(["ci:ignore-whys"])
    assert passed
    assert results["ci:ignore-whys"]["status"] == "success"
    # Unprefixed: a `ci: ` prefix on every line hides each file:line from the verdict.
    assert any(
        line.startswith("ignore-whys: OK")
        for line in results["ci:ignore-whys"]["output"].splitlines()
    )


def test_run_reports_a_failed_task_and_still_runs_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PNPM_AUDIT_LEVEL", "bogus")
    results, _, passed = _run(["ci:pnpm-audit", "ci:ignore-whys"])
    assert not passed
    assert results["ci:pnpm-audit"]["status"] == "failure"
    assert "PNPM_AUDIT_LEVEL must be one of" in results["ci:pnpm-audit"]["output"]
    assert results["ci:ignore-whys"]["status"] == "success"


def test_a_task_that_rewrites_tracked_files_runs_before_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run_one(task: str, report: nx_affected.OnDone) -> bool:
        report(task, {"status": "success", "code": 0, "output": ""})
        return True

    monkeypatch.setattr(nx_affected, "_run_one", fake_run_one)
    _, order, _ = _run(["ci:ignore-whys", "ci:cli-config-schema"])
    assert order[0] == "ci:cli-config-schema"


def test_checks_sharing_the_services_take_turns_beside_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gates = ["api:db-check", "api:db-splinter"]
    beside = threading.Barrier(2, timeout=10)
    running: list[str] = []
    overlapped: list[str] = []

    def run_one(task: str, report: nx_affected.OnDone) -> bool:
        if task in gates:
            overlapped.extend(running)
            running.append(task)
        # Broken unless a gate and the static check are in here at the same moment.
        if task in (gates[0], "ci:ignore-whys"):
            beside.wait()
        if task in gates:
            running.remove(task)
        report(task, {"status": "success", "code": 0, "output": ""})
        return True

    monkeypatch.setattr(nx_affected, "_run_one", run_one)

    results, _, passed = _run([*gates, "ci:ignore-whys"])

    assert passed
    assert set(results) == {*gates, "ci:ignore-whys"}
    assert overlapped == []


def test_every_check_that_takes_the_test_services_shares_them() -> None:
    """One left out would run beside the others on the same databases, or alone on the machine."""
    takes = {
        f"{project}:{target}"
        for project, node in nx_affected._graph().items()
        for target, spec in node["data"]["targets"].items()
        if "test-services.sh exec" in (spec.get("options") or {}).get("command", "")
    }
    checks = {task: check for task, check in nx_affected.checks().items() if task in takes}

    assert {task for task, check in checks.items() if check.shares != "test-services"} == set()
    assert len(checks) >= 5


def test_a_one_command_check_starts_in_its_directory_without_nx() -> None:
    argv, cwd, env = nx_affected._launch("cli:test")

    assert argv == ["sh", "-c", "pnpm vitest run --config vitest.config.ts"]
    assert cwd == REPO_ROOT / "packages/cli"
    assert env["NX_WORKSPACE_ROOT"] == str(REPO_ROOT)
    assert env["PATH"].split(":")[:3] == [
        str(REPO_ROOT / "packages/cli/node_modules/.bin"),
        str(REPO_ROOT / "packages/node_modules/.bin"),
        str(REPO_ROOT / "node_modules/.bin"),
    ]


def test_a_checks_own_environment_reaches_its_command() -> None:
    _, _, env = nx_affected._launch("api:db-check")
    assert env["LOG_LEVEL"] == "ERROR"


@pytest.mark.parametrize("task", ["gaia-connect:check"])
def test_a_target_nx_does_more_for_still_goes_through_nx(task: str) -> None:
    argv, _, _ = nx_affected._launch(task)
    assert argv[:3] == [str(nx_affected.NX_BIN), "run", task]


@pytest.fixture
def graph_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Point the graph reader at a checkout whose nx is a counter, and return the names it was asked for."""
    built: list[str] = []

    def nx(*args: str, stdin: str | None = None) -> str:
        del stdin
        built.append(args[1])
        Path(args[1].removeprefix("--file=")).write_text('{"graph": {"nodes": {}}}')
        return ""

    (tmp_path / "nx.json").write_text("{}")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.delenv(nx_affected.NX_GRAPH_ENV, raising=False)
    monkeypatch.setattr(nx_affected, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(nx_affected, "GRAPH_CACHE", tmp_path / ".nx" / "gaia-graph")
    monkeypatch.setattr(nx_affected, "_nx", nx)
    monkeypatch.setattr(nx_affected, "_graph", nx_affected._graph.__wrapped__)
    return built


def test_the_graph_is_built_once_for_the_same_project_files(graph_checkout: list[str]) -> None:
    nx_affected._graph()
    nx_affected._graph()
    assert len(graph_checkout) == 1


@pytest.mark.parametrize("name", ["nx.json", "apps/new/project.json", "apps/new/package.json"])
def test_a_changed_or_new_project_file_builds_the_graph_again(
    graph_checkout: list[str], tmp_path: Path, name: str
) -> None:
    nx_affected._graph()
    (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / name).write_text('{"name": "changed"}')
    nx_affected._graph()
    assert len(graph_checkout) == 2


def test_only_a_graph_no_run_has_built_for_a_day_is_dropped(
    graph_checkout: list[str], tmp_path: Path
) -> None:
    """Dropped at once, it went from under a run beside this one that was about to read it."""
    cache = tmp_path / ".nx" / "gaia-graph"
    cache.mkdir(parents=True)
    for name in ("recent", "old"):
        (cache / f"{name}.json").write_text("{}")
    past = time.time() - nx_affected.GRAPH_KEPT_SECONDS - 60
    os.utime(cache / "old.json", (past, past))

    nx_affected._graph()

    assert (cache / "recent.json").exists()
    assert not (cache / "old.json").exists()
    assert len(graph_checkout) == 1


def test_a_graph_built_while_a_project_file_changed_is_not_kept(
    graph_checkout: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Undoing the edit would have read the edited project's graph back."""
    build = nx_affected._nx

    def edited_meanwhile(*args: str, stdin: str | None = None) -> str:
        (tmp_path / "nx.json").write_text('{"edited": true}')
        return build(*args, stdin=stdin)

    monkeypatch.setattr(nx_affected, "_nx", edited_meanwhile)
    nx_affected._graph()
    monkeypatch.setattr(nx_affected, "_nx", build)
    (tmp_path / "nx.json").write_text("{}")
    nx_affected._graph()

    assert len(graph_checkout) == 2


def test_nx_reads_a_file_list_twice_the_repos_size() -> None:
    """Regression: as arguments, pnpm overflows its call stack past about 14,000 of them."""
    files = ["scripts/ci/baselines.py", *(f"docs/no-page-{n}.mdx" for n in range(30_000))]
    assert nx_affected.explain(["plr-complexity"], ["--stdin"], "\n".join(files))


def test_a_failing_nx_command_raises_with_what_nx_said() -> None:
    with pytest.raises(
        nx_affected.NxFailedError, match=r"`nx show project no-such-project` exited [1-9]"
    ) as failed:
        nx_affected._nx("show", "project", "no-such-project")
    assert "no-such-project" in str(failed.value).split("\n", 1)[1]


# ── the verified tier: a master push the merge queue already passed ─────────


def _check(
    task: str,
    job: str,
    events: tuple[str, ...] | None = None,
    branch: str | None = None,
    runner: str = "nx",
) -> nx_affected.Check:
    return nx_affected.Check(
        task=task, job=job, check=task.split(":", 1)[1], area="build",
        events=events, branch=branch, reuse=True, runner=runner,
    )  # fmt: skip


VERIFIED_CHECKS = {
    c.task: c
    for c in [
        _check("ci:ruff", "lint-python"),
        _check("web:build", "ts-build-test"),
        _check("ci:web-bundle", "web-build"),
        _check("ci:analytics-sync", "lint-mixed", events=("push",), branch="master", runner="step"),
        _check("ci:analytics-check", "lint-mixed"),
        _check("api:test", "test-python"),
        _check("web:e2e-screen", "web-e2e-screen"),
        _check("bot-harness:e2e", "bot-harness-e2e"),
        _check("ci:desktop-package-deps", "desktop-build", events=("merge_group", "push")),
    ]
}


@pytest.fixture
def verified_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nx_affected, "checks", lambda: VERIFIED_CHECKS)
    monkeypatch.setattr(nx_affected, "release_groups", lambda _selection: [])


def _published(tier: str) -> dict[str, object]:
    selection = nx_affected.Selection(tasks={task: [] for task in VERIFIED_CHECKS})
    published = nx_affected.outputs(selection, "push", "master", tier)
    return {key: json.loads(value) for key, value in published.items()}


@pytest.mark.usefixtures("verified_checks")
def test_a_verified_push_keeps_only_the_shipped_bundle_and_the_master_only_publishing() -> None:
    published = _published("verified")

    assert published["tasks"] == ["ci:analytics-sync", "ci:web-bundle", "web:build"]
    assert published["jobs"] == ["lint-mixed", "web-build"]
    assert published["job_tasks"] == {
        "lint-mixed": ["ci:analytics-sync"],
        "web-build": ["ci:web-bundle"],
    }


@pytest.mark.usefixtures("verified_checks")
def test_the_full_tier_keeps_every_affected_check() -> None:
    published = _published("full")

    assert published["tasks"] == sorted(VERIFIED_CHECKS)
    jobs = sequence(published["jobs"])
    assert {
        "test-python",
        "ts-build-test",
        "web-e2e-screen",
        "bot-harness-e2e",
        "desktop-build",
    } <= set(jobs)


def _production_deploy_gates() -> dict[str, list[str]]:
    """Map each ci.yml production job to the affected tasks its `if:` waits on."""
    ci = mapping(yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()))
    jobs = {name: mapping(job) for name, job in mapping(ci["jobs"]).items()}
    return {
        name: DETECT_TASK_GATE.findall(str(job.get("if", "")))
        for name, job in jobs.items()
        if job.get("environment") == "production"
    }


@pytest.mark.usefixtures("verified_checks")
def test_a_verified_push_keeps_every_task_a_production_deploy_waits_on() -> None:
    """Regression: a verified push dropped usercontent-worker:build, so the Worker never deployed."""
    gates = _production_deploy_gates()
    assert gates.get("deploy-usercontent-worker"), (
        "the Worker deploy no longer gates on detect's tasks"
    )
    for job, tasks in gates.items():
        for task in tasks:
            selection = nx_affected.Selection(tasks={task: []})
            published = json.loads(
                nx_affected.outputs(selection, "push", "master", "verified")["tasks"]
            )
            assert published == [task], f"{job} waits on {task}, which a verified push drops"


# ── a batch-only check, and the release tier ───────────────────────────────

MUTATION = nx_affected.Check(
    task="ci:test-mutation", job="test-mutation", check=None, area=None,
    events=("merge_group", "workflow_dispatch"), branch=None, reuse=True, runner="nx",
)  # fmt: skip
SHIP_CHECKS = {MUTATION.task: MUTATION, "ci:ruff": _check("ci:ruff", "lint-python")}


@pytest.fixture
def ship_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nx_affected, "checks", lambda: SHIP_CHECKS)
    monkeypatch.setattr(nx_affected, "release_groups", lambda _selection: [])


def _jobs(event: str, tier: str = "fast") -> list[str]:
    selection = nx_affected.Selection(tasks={task: [] for task in SHIP_CHECKS})
    jobs: list[str] = json.loads(nx_affected.outputs(selection, event, None, tier)["jobs"])
    return jobs


@pytest.mark.usefixtures("ship_checks")
def test_a_job_an_earlier_manual_run_passed_is_dropped_with_its_tasks() -> None:
    """Coverage gates on the task, and has nothing to combine when test-python did not run."""
    selection = nx_affected.Selection(tasks={"ci:ruff": [], "ci:test-mutation": [], "x:build": []})

    published = nx_affected.outputs(
        selection, "workflow_dispatch", None, "full", frozenset({"lint-python"})
    )

    assert json.loads(published["jobs"]) == ["test-mutation"]
    assert json.loads(published["tasks"]) == ["ci:test-mutation", "x:build"]


def _only(*names: str) -> dict[str, object]:
    selection = nx_affected.Selection(tasks={task: [] for task in SHIP_CHECKS})
    published = nx_affected.outputs(selection, "merge_group", None, "full", only=list(names))
    return {key: json.loads(value) for key, value in published.items()}


@pytest.mark.usefixtures("ship_checks")
@pytest.mark.parametrize(
    ("names", "jobs", "tasks"),
    [
        pytest.param(["lint-python"], ["lint-python"], ["ci:ruff"], id="a-plain-job"),
        pytest.param(
            ["mutation (shard 2/3 (4 modules) (services))", "quality-gate"],
            ["test-mutation"],
            ["ci:test-mutation"],
            id="a-shard-and-the-gate-that-repeats-it",
        ),
        pytest.param(["detect"], [], [], id="detect-runs-anyway"),
    ],
)
def test_a_run_limited_to_some_checks_starts_only_their_jobs(
    names: list[str], jobs: list[str], tasks: list[str]
) -> None:
    published = _only(*names)

    assert published["jobs"] == jobs
    assert published["tasks"] == tasks


@pytest.mark.usefixtures("ship_checks")
@pytest.mark.parametrize("name", ["coverage", "quality-gate", "no such (", "ruff"])
def test_a_check_no_job_answers_to_fails_the_run(name: str) -> None:
    """Running nothing would read as a pass, and clear the PR that broke it."""
    with pytest.raises(only_checks.UnknownCheckError):
        _only(name)


@pytest.mark.usefixtures("ship_checks")
@pytest.mark.parametrize(
    ("event", "jobs"),
    [
        pytest.param("pull_request", ["lint-python"], id="a-pr-push"),
        pytest.param("merge_group", ["lint-python", "test-mutation"], id="the-batch"),
        pytest.param("workflow_dispatch", ["lint-python", "test-mutation"], id="a-dispatch"),
    ],
)
def test_mutation_runs_in_the_batch_never_on_a_pr_push(event: str, jobs: list[str]) -> None:
    assert _jobs(event) == jobs


@pytest.mark.usefixtures("ship_checks")
def test_a_release_please_pr_runs_no_lane() -> None:
    assert _jobs("pull_request", tier="release") == []
