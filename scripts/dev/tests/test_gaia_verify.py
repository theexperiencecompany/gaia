"""mise ci:local (scripts/dev/gaia_verify.py): the files each check is handed, and a checkout nx cannot run in."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

_SYS_PATH = list(sys.path)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gaia_verify  # the path insert above must precede this import

sys.path[:] = _SYS_PATH

REPO_ROOT = Path(__file__).resolve().parents[3]
nx_affected = gaia_verify.nx_affected
NX_AFFECTED_PY = Path(nx_affected.__file__)
TASK = "ci:file-size"
CHANGED = "apps/bots/src/report,format.mjs"
CHECK = nx_affected.Check(
    task=TASK,
    job="lint-node",
    check="file-size",
    area="node",
    events=None,
    branch=None,
    reuse=True,
    runner="nx",
)


@pytest.fixture(autouse=True)
def restore_environ() -> Iterator[None]:
    """Restore os.environ after each test, which main() writes its handoff into directly."""
    before = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(before)


def handed_files(task: str) -> str:
    """Read the files changes.sh scoped hands the check, through nx_affected.py --files-for."""
    return subprocess.run(
        [sys.executable, str(NX_AFFECTED_PY), "--files-for", task, "--base", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def _repo_with_the_change(root: Path) -> None:
    """Make root a repository whose origin/master is its only commit, with CHANGED uncommitted."""
    if (root / ".git").exists():
        return
    git = ("git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "base"], check=True)
    subprocess.run([*git, "update-ref", "refs/remotes/origin/master", "HEAD"], check=True)
    (root / ".git/info/exclude").write_text(f"{gaia_verify.LOG_ROOT}/\n")
    (root / CHANGED).parent.mkdir(parents=True)
    (root / CHANGED).write_text("one")


def _commit_the_change(root: Path) -> None:
    git = ("git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com")
    subprocess.run([*git, "add", CHANGED], check=True)
    subprocess.run([*git, "commit", "-qm", "the change"], check=True)


def run_ci_local(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *argv: str,
    selects: list[str | None] | None = None,
    while_it_runs: Callable[[], None] = lambda: None,
    status: str = "success",
    check: nx_affected.Check = CHECK,
) -> dict[str, str]:
    """Run main() over a branch that changed one .mjs file; return what each check that ran was handed."""
    _repo_with_the_change(tmp_path)
    monkeypatch.chdir(tmp_path)
    reasons = [{"kind": "input-file", "file": CHANGED, "pattern": "{workspaceRoot}/**/*.mjs"}]
    monkeypatch.setattr(nx_affected, "checks", lambda: {TASK: check})

    def fake_select(_range: list[str], stdin: str | None = None) -> nx_affected.Selection:
        if selects is not None:
            selects.append(stdin)
        return nx_affected.Selection({TASK: reasons})

    monkeypatch.setattr(nx_affected, "select", fake_select)
    monkeypatch.setattr(nx_affected, "env_inputs", lambda: ["GAIA_TS_CHECKER"])
    monkeypatch.setattr(gaia_verify, "_nx_parallel", lambda _root: 1)
    monkeypatch.setenv("GH_BASE", "origin/master")
    handed: dict[str, str] = {}

    def fake_run(tasks: list[str], _parallel: int, on_done: nx_affected.OnDone) -> bool:
        for task in tasks:
            handed[task] = handed_files(task)
            while_it_runs()
            on_done(task, {"status": status, "code": 0, "output": ""})
        return True

    monkeypatch.setattr(nx_affected, "run", fake_run)
    monkeypatch.setattr(sys, "argv", ["gaia_verify.py", *argv])
    assert gaia_verify.main() == (0 if status == "success" else 1)
    return handed


def test_only_hands_the_check_the_changed_files_it_reads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert run_ci_local(monkeypatch, tmp_path, "--only", "file-size") == {TASK: f"{CHANGED}\n"}


def test_all_hands_every_check_a_full_scan(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert run_ci_local(monkeypatch, tmp_path, "--all") == {TASK: f"{nx_affected.FULL_SCAN}\n"}


def test_default_scope_hands_the_check_the_changed_files_it_reads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert run_ci_local(monkeypatch, tmp_path) == {TASK: f"{CHANGED}\n"}


def test_a_filename_with_a_comma_reaches_nx_whole_on_stdin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    selects: list[str | None] = []
    run_ci_local(monkeypatch, tmp_path, selects=selects)
    assert selects == [CHANGED]


def test_only_dry_run_never_asks_nx(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    selects: list[str | None] = []
    assert (
        run_ci_local(monkeypatch, tmp_path, "--only", "file-size", "--dry-run", selects=selects)
        == {}
    )
    assert selects == []


def test_the_checks_are_handed_the_base_ci_local_resolved(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    run_ci_local(monkeypatch, tmp_path, "--all", "--base", "HEAD")
    assert os.environ["GAIA_PR_BASE"] == "HEAD"


def test_each_run_writes_its_verdicts_under_its_own_log_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression: regression-proof wrote verify-logs/verdicts beside harness-tests, which watches it."""
    monkeypatch.setenv("GAIA_VERDICT_DIR", "/somewhere/shared")
    run_ci_local(monkeypatch, tmp_path, "--only", "file-size")
    verdicts = Path(os.environ["GAIA_VERDICT_DIR"])
    assert verdicts.name == "verdicts"
    assert verdicts.parent.parent == tmp_path.resolve() / gaia_verify.LOG_ROOT
    assert verdicts.parent.name != "verdicts"


def test_a_check_that_passed_on_these_changes_is_not_run_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression: the pre-push hook ran for 9 minutes what `mise ci:local` had just passed."""
    assert TASK in run_ci_local(monkeypatch, tmp_path)
    assert run_ci_local(monkeypatch, tmp_path) == {}
    assert TASK in run_ci_local(monkeypatch, tmp_path, "--fresh")
    assert TASK in run_ci_local(monkeypatch, tmp_path, "--only", "file-size")


def test_an_edit_to_a_file_the_check_reads_runs_it_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    run_ci_local(monkeypatch, tmp_path)
    (tmp_path / CHANGED).write_text("two")
    assert TASK in run_ci_local(monkeypatch, tmp_path)


def test_a_deleted_file_runs_the_check_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _repo_with_the_change(tmp_path)
    _commit_the_change(tmp_path)
    run_ci_local(monkeypatch, tmp_path)
    (tmp_path / CHANGED).unlink()
    assert TASK in run_ci_local(monkeypatch, tmp_path)


def test_a_failed_check_runs_again(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    run_ci_local(monkeypatch, tmp_path, status="failure")
    assert TASK in run_ci_local(monkeypatch, tmp_path)


def test_a_file_edited_while_the_check_ran_is_not_called_passed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    edited = tmp_path / CHANGED
    run_ci_local(monkeypatch, tmp_path, while_it_runs=lambda: edited.write_text("mid-run") and None)
    assert TASK in run_ci_local(monkeypatch, tmp_path)
    edited.write_text("one")
    assert TASK in run_ci_local(monkeypatch, tmp_path)


def test_a_check_that_reads_the_environment_runs_again_when_it_changed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    run_ci_local(monkeypatch, tmp_path)
    monkeypatch.setenv("GAIA_TS_CHECKER", "tsc")
    assert TASK in run_ci_local(monkeypatch, tmp_path)


def test_the_secret_scan_runs_again_once_the_scanned_file_is_committed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Gitleaks reads base..HEAD: it passes on a secret nothing has committed yet."""
    scan = replace(CHECK, reads_commits=True)
    assert TASK in run_ci_local(monkeypatch, tmp_path, check=scan)
    assert run_ci_local(monkeypatch, tmp_path, check=scan) == {}
    _commit_the_change(tmp_path)
    assert TASK in run_ci_local(monkeypatch, tmp_path, check=scan)


def test_gitleaks_is_marked_as_reading_commits() -> None:
    targets = json.loads((REPO_ROOT / "tools/ci/project.json").read_text())["targets"]
    assert targets["gitleaks"]["metadata"]["ci"]["reads_commits"] is True


def test_a_file_that_became_changed_during_the_run_keeps_the_pass_from_being_kept(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The check may have read it, and its key names only the files changed at the start."""
    other = tmp_path / "other.txt"
    run_ci_local(monkeypatch, tmp_path, while_it_runs=lambda: other.write_text("x") and None)
    other.unlink()
    assert TASK in run_ci_local(monkeypatch, tmp_path)


@pytest.mark.parametrize("forced", [("--fresh",), ("--only", "file-size")])
def test_a_forced_run_that_fails_takes_the_earlier_pass_away(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, forced: tuple[str, ...]
) -> None:
    run_ci_local(monkeypatch, tmp_path)
    run_ci_local(monkeypatch, tmp_path, *forced, status="failure")
    assert TASK in run_ci_local(monkeypatch, tmp_path)


def test_a_suite_runs_locally_only_when_its_own_code_changed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression: every push ran the 5-minute harness suite and the 8-minute protocol models."""
    assert (
        run_ci_local(monkeypatch, tmp_path, check=replace(CHECK, local_paths=("scripts/",))) == {}
    )
    assert TASK in run_ci_local(
        monkeypatch,
        tmp_path,
        "--only",
        "file-size",
        check=replace(CHECK, local_paths=("scripts/",)),
    )
    assert TASK in run_ci_local(
        monkeypatch, tmp_path, "--fresh", check=replace(CHECK, local_paths=("apps/bots/",))
    )


def _checkout_without_node_modules(tmp_path: Path) -> Path:
    """Build a git checkout carrying ci:local and the nx lib it reads, and no node_modules."""
    root = tmp_path / "checkout"
    for rel in (
        "scripts/dev/gaia_verify.py",
        "scripts/ci/lib/local_passes.py",
        "scripts/ci/lib/local_store.py",
        "scripts/ci/lib/nx_affected.py",
        "scripts/ci/lib/only_checks.py",
    ):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO_ROOT / rel, root / rel)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def test_ci_local_without_node_modules_names_the_install_command(tmp_path: Path) -> None:
    """Regression: a fresh worktree got a CalledProcessError traceback from `nx graph`."""
    root = _checkout_without_node_modules(tmp_path)
    # Strip any CI-inherited NX_GRAPH_FILE so the fresh checkout actually attempts `nx graph`.
    env = {k: v for k, v in os.environ.items() if k != nx_affected.NX_GRAPH_ENV}

    process = subprocess.run(
        [sys.executable, str(root / "scripts" / "dev" / "gaia_verify.py"), "--list"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert process.returncode == 2
    assert process.stderr.strip().splitlines() == [
        f"ci:local: node_modules is not installed in {root.resolve()}, so nx cannot run. "
        "Run: pnpm install --frozen-lockfile"
    ]


def _check(name: str, runner: str, *, command: bool) -> nx_affected.Check:
    return nx_affected.Check(
        task=f"ci:{name}",
        job="scan",
        check=name,
        area="security",
        events=("merge_group",),
        branch=None,
        reuse=True,
        runner=runner,
        command=command,
    )


def test_a_step_check_with_a_command_runs_locally(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: trivy, which CI runs as an action step, had no local run at all."""
    checks = {
        "ci:trivy": _check("trivy", "action", command=True),
        "ci:analytics-sync": _check("analytics-sync", "step", command=False),
        "ci:semgrep": _check("semgrep", "nx", command=True),
    }
    monkeypatch.setattr(nx_affected, "checks", lambda: checks)

    assert sorted(gaia_verify.local_checks()) == ["semgrep", "trivy"]
    assert gaia_verify.ci_only_checks() == ["analytics-sync"]


def _gate(
    task: str,
    job: str,
    *,
    command: bool = True,
    local: str | None = None,
    why_not_local: str | None = None,
) -> nx_affected.Check:
    return nx_affected.Check(
        task=task,
        job=job,
        check=None,
        area=None,
        events=None,
        branch=None,
        reuse=True,
        runner="nx",
        command=command,
        local=local,
        why_not_local=why_not_local,
    )


def test_list_names_each_whole_job_lane_and_how_to_run_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: --list said nothing about docker-image, web-build, desktop-build, e2e-agentic or coverage."""
    checks = {
        "ci:web-bundle": _gate("ci:web-bundle", "web-build", command=False, local="cf:build"),
        "ci:desktop-package": _gate("ci:desktop-package", "desktop-build", command=False),
        "ci:desktop-package-deps": _gate(
            "ci:desktop-package-deps", "desktop-build", command=False, local="electron-builder"
        ),
        "api:test:browser": _gate("api:test:browser", "engines", why_not_local="Linux only"),
        "cli:selfhost-e2e": _gate("cli:selfhost-e2e", "selfhost-e2e"),
        "ci:mystery": _gate("ci:mystery", "mystery", command=False),
    }
    monkeypatch.setattr(nx_affected, "checks", lambda: checks)
    monkeypatch.setattr(sys, "argv", ["gaia_verify.py", "--list"])

    assert gaia_verify.main() == 0

    lines = {
        line.split()[0]: line.split(None, 1)[1]
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("  ")
    }
    assert lines == {
        "desktop-build": "run: electron-builder",
        "engines": "not here: Linux only",
        "mystery": "no local route recorded on ci:mystery's metadata.ci",
        "selfhost-e2e": "run: pnpm nx run cli:selfhost-e2e",
        "web-build": "run: cf:build",
    }
