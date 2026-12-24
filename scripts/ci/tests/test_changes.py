"""changes.sh: the diff every lane scopes itself to.

Driven against a real throwaway git repo — the script's whole job is git
plumbing, so stubbing git would test the stub.

Each test names a way the answer could be wrong in the direction that costs a
green PR on a broken tree:

* `files` must print `__FULL__` and nothing else on a push, or every scoped
  lane reports "no changed files — skipping" on the one branch that needs
  scanning.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
import subprocess

import pytest

CI = Path(__file__).resolve().parent.parent
SCRIPT = CI / "changes.sh"
HOST_PATH = "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
    "PATH": HOST_PATH,
    "HOME": "/tmp",
}


def _host_tools(bin_dir: Path, *, timeout: bool) -> str:
    """Return a PATH of the host's tools, with timeout a pass-through stub or absent."""
    bin_dir.mkdir()
    for source in map(Path, HOST_PATH.split(":")):
        if not source.is_dir():
            continue
        for tool in source.iterdir():
            target = bin_dir / tool.name
            if tool.name not in {"timeout", "gtimeout"} and not target.exists():
                target.symlink_to(tool)
    if timeout:
        stub = bin_dir / "timeout"
        stub.write_text('#!/bin/sh\nshift\nexec "$@"\n')
        stub.chmod(0o755)
    return str(bin_dir)


@pytest.fixture(scope="module", autouse=True)
def _timeout_on_path(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Give every run a timeout, which CI's base refresh requires and not every host has."""
    bin_dir = tmp_path_factory.mktemp("tools") / "bin"
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(GIT_ENV, "PATH", _host_tools(bin_dir, timeout=True))
        yield


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, env=GIT_ENV, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Return a repo with a `master` commit and a branch on top of it."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "master")
    for rel in ("apps/api/Dockerfile", "apps/api/Dockerfile.dockerignore", ".dockerignore"):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("base\n")
    (root / "app.py").write_text("x = 1\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    # A real `origin`: the `*-inputs` subcommands fetch it before diffing, so a repo with
    # only a remote-tracking ref would fail on the fetch rather than exercise
    # the diff.
    origin = tmp_path / "origin.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", "-b", "master", str(origin)],
        check=True,
        env=GIT_ENV,
        capture_output=True,
    )
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "push", "-q", "origin", "master")
    _git(root, "checkout", "-qb", "feature")
    return root


def test_files_prints_only_the_full_sentinel_on_a_push(repo: Path) -> None:
    proc = subprocess.run(
        ["bash", str(SCRIPT), "files", "py"],
        cwd=repo,
        env={**GIT_ENV, "GITHUB_ACTIONS": "true", "GITHUB_BASE_REF": ""},
        capture_output=True,
        text=True,
        check=True,
    )
    # Byte-for-byte: callers compare with `[ "$FILES" = "__FULL__" ]`.
    assert proc.stdout == "__FULL__\n"


def test_a_stale_base_ref_is_refreshed_before_the_diff(repo: Path, tmp_path: Path) -> None:
    """The base diff must follow the base branch, not a leftover copy of it.

    actions/checkout narrows remote.origin.fetch to the ref it checked out, and
    the self-hosted runner reuses its workspace, so refs/remotes/origin/<base>
    can survive from an earlier job pointing at an old commit. Under that
    narrowed refspec a bare `git fetch origin <branch>` updates FETCH_HEAD only
    and leaves the remote-tracking ref alone, so the merge-base resolves far
    behind the real base and the diff silently widens to most of the branch —
    which is a scoped lane grading a PR on changes it does not own.
    """
    # A base branch that has since moved on, and a feature branched off its tip.
    _git(repo, "checkout", "-q", "master")
    _git(repo, "checkout", "-qb", "base")
    (repo / "only_on_base.py").write_text("base = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base moves")
    _git(repo, "push", "-q", "origin", "base")
    _git(repo, "checkout", "-qb", "topic")
    (repo / "mine.py").write_text("mine = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "my one change")

    # Age the remote-tracking ref, then narrow the refspec so a bare fetch
    # cannot repair it — exactly the state checkout leaves on the box.
    _git(repo, "update-ref", "refs/remotes/origin/base", "master")
    _git(repo, "config", "remote.origin.fetch", "+refs/heads/master:refs/remotes/origin/master")

    proc = subprocess.run(
        ["bash", str(SCRIPT), "files", "py"],
        cwd=repo,
        env={
            **GIT_ENV,
            "GITHUB_ACTIONS": "true",
            "GITHUB_BASE_REF": "base",
        },
        capture_output=True,
        text=True,
        check=True,
    )

    # Only this PR's own file. only_on_base.py belongs to the base branch and
    # appears here only when the merge-base has fallen back past it.
    assert proc.stdout.split() == ["mine.py"]


# ---------------------------------------------------------------------------
# `base` — the branch this PR is REALLY based on.
#
# For a PR in a native GitHub stack the `pull_request` payload carries the
# stack's TRUNK in base.ref, not the PR's parent. Measured 2026-09-11 on
# #1161/#1202/#1175: `gh api pulls/N --jq .base.ref` named the parent for each
# while `github.base_ref` inside every job said `master`, from the morning's
# `gh stack link` onward. Every lane scopes to that value, so all three PRs
# linted, type-checked and mutated the entire stack — #1175's mutation plan
# took 119 modules for a one-module diff.
#
# The API is the only source that tells the truth, so the run asks it once and
# hands the answer down as $GAIA_PR_BASE.
# ---------------------------------------------------------------------------

TRUNK = "master"
PARENT = "feat/the-pr-below-this-one"


def _fake_gh(tmp_path: Path, stdout: str = "", exit_code: int = 0) -> str:
    """Put a `gh` that answers the pulls API on PATH and return the new PATH."""
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "{stdout}"\nexit {exit_code}\n')
    gh.chmod(0o755)
    return f"{bin_dir}:{GIT_ENV['PATH']}"


def _base(repo: Path, tmp_path: Path, path: str, **env: str) -> tuple[str, str]:
    out = tmp_path / "gh_output"
    out.write_text("")
    proc = subprocess.run(
        ["bash", str(SCRIPT), "base"],
        cwd=repo,
        env={
            **GIT_ENV,
            "PATH": path,
            "GITHUB_REPOSITORY": "theexperiencecompany/gaia",
            "GITHUB_OUTPUT": str(out),
            **env,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip(), out.read_text()


def test_base_prefers_the_api_over_the_event_payload(repo: Path, tmp_path: Path) -> None:
    # The whole point: the payload says trunk, the API says parent, the parent
    # wins. Reversing this is the bug, and it is invisible — every lane just
    # quietly scopes to the bottom of the stack.
    resolved, _ = _base(
        repo,
        tmp_path,
        _fake_gh(tmp_path, PARENT),
        PR_NUMBER="1175",
        GITHUB_BASE_REF=TRUNK,
    )

    assert resolved == PARENT


def test_base_falls_back_to_the_payload_when_there_is_no_pr(repo: Path, tmp_path: Path) -> None:
    # A push has no PR to ask about. The payload's base ref (empty on a push) is
    # then the answer, and `files` turns an empty one into the full-scan
    # sentinel exactly as it always has.
    resolved, _ = _base(repo, tmp_path, _fake_gh(tmp_path, PARENT), GITHUB_BASE_REF=TRUNK)

    assert resolved == TRUNK


def test_base_says_so_out_loud_when_the_api_call_fails(repo: Path, tmp_path: Path) -> None:
    # It falls back rather than failing the run — a GitHub API blip must not red
    # every PR — but the fallback is the WRONG base for a stacked PR, so it
    # cannot be silent. This is the one line that tells a reader why a lane
    # suddenly scoped to the whole stack.
    out = tmp_path / "gh_output"
    out.write_text("")
    proc = subprocess.run(
        ["bash", str(SCRIPT), "base"],
        cwd=repo,
        env={
            **GIT_ENV,
            "PATH": _fake_gh(tmp_path, "gh: HTTP 503", exit_code=1),
            "GITHUB_REPOSITORY": "theexperiencecompany/gaia",
            "GITHUB_OUTPUT": str(out),
            "PR_NUMBER": "1175",
            "GITHUB_BASE_REF": TRUNK,
        },
        capture_output=True,
        text=True,
        check=False,
    )

    assert proc.returncode == 0
    assert "::warning::" in proc.stdout + proc.stderr
    assert proc.stdout.strip().endswith(TRUNK)


def test_files_scopes_to_the_resolved_base_not_the_payload(repo: Path) -> None:
    # The end-to-end shape of the bug, in one repo: a commit on the parent and a
    # commit of our own. Scoped to the payload (trunk) BOTH show up; scoped to
    # the resolved parent, only ours does.
    _git(repo, "checkout", "-q", "master")
    _git(repo, "checkout", "-qb", "parent")
    (repo / "from_the_pr_below.py").write_text("x = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "the PR below this one")
    _git(repo, "push", "-q", "origin", "parent")
    _git(repo, "checkout", "-qb", "stacked")
    (repo / "ours.py").write_text("y = 2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "our one file")

    def files(**env: str) -> list[str]:
        proc = subprocess.run(
            ["bash", str(SCRIPT), "files", "py"],
            cwd=repo,
            env={**GIT_ENV, "GITHUB_ACTIONS": "true", **env},
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout.split()

    assert files(GITHUB_BASE_REF="master") == ["from_the_pr_below.py", "ours.py"]
    assert files(GITHUB_BASE_REF="master", GAIA_PR_BASE="parent") == ["ours.py"]


# ---------------------------------------------------------------------------
# The merge queue: a merge_group run has no PR number and no GITHUB_BASE_REF.
# Its base is the queue's target branch (`merge_group.base_ref`), not the group
# it was built on: the queue merges every group below a green head, so the head's
# run must cover the PRs ahead of it too.
# ---------------------------------------------------------------------------


def _rev(repo: Path, ref: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", ref],
        check=True,
        env=GIT_ENV,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _queue(repo: Path) -> str:
    """Build a group commit for the PR ahead in the queue and ours on top; return the one ahead."""
    _git(repo, "checkout", "-q", "master")
    _git(repo, "checkout", "-qb", "gh-readonly-queue/master/pr-1-aaaa")
    (repo / "ahead.py").write_text("a = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "the PR ahead in the queue")
    ahead = _rev(repo, "HEAD")
    (repo / "ours.py").write_text("b = 2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "our PR")
    # GitHub holds every queue commit, so a fetch of the base sha succeeds there too.
    _git(repo, "push", "-q", "origin", "HEAD")
    return ahead


def _task_files(repo: Path, task_map: str) -> str:
    """Write detect's task-files artifact for the repo and return its path."""
    path = repo.parent / "task-files.json"
    path.write_text(task_map)
    return str(path)


def _run(repo: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        cwd=repo,
        env={**GIT_ENV, "GITHUB_ACTIONS": "true", **env},
        capture_output=True,
        text=True,
        check=False,
    )


def test_base_on_a_merge_group_is_the_queues_target_branch(repo: Path, tmp_path: Path) -> None:
    """Regression: a green head vouched for a queued PR its run had scoped out (#2265)."""
    _queue(repo)

    resolved, output = _base(
        repo, tmp_path, _fake_gh(tmp_path, PARENT), QUEUE_BASE_REF="refs/heads/master"
    )

    assert resolved == "master"
    assert output.strip() == "base_ref=master"


def test_files_on_a_merge_group_covers_the_prs_ahead_in_the_queue(repo: Path) -> None:
    _queue(repo)

    proc = _run(repo, "files", "py", GAIA_PR_BASE="master")

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.split() == ["ahead.py", "ours.py"]


def test_base_rev_names_a_branch_by_its_remote_and_a_commit_as_itself(repo: Path) -> None:
    ahead = _queue(repo)

    assert _run(repo, "base-rev", GAIA_PR_BASE="master").stdout.strip() == "origin/master"
    assert _run(repo, "base-rev", GAIA_PR_BASE=ahead).stdout.strip() == ahead


def test_base_rev_refuses_a_base_it_cannot_resolve(repo: Path) -> None:
    proc = _run(repo, "base-rev", GAIA_PR_BASE="no-such-branch")

    assert proc.returncode != 0
    assert "no-such-branch" in proc.stderr


def test_files_for_a_task_nx_marked_for_a_full_scan_is_full(repo: Path) -> None:
    """A config change selects the check but changes none of the files it reads; scoping it to them skipped it."""
    proc = _run(
        repo, "files", "--task", "ci:ruff", "py", GAIA_PR_BASE="master",
        TASK_FILES_PATH=_task_files(repo, '{"ci:ruff": "__FULL__"}'),
    )  # fmt: skip
    assert proc.stdout.strip() == "__FULL__", proc.stderr


def test_files_for_a_task_are_the_files_nx_matched_to_it(repo: Path) -> None:
    """A changed file outside the task's inputs (tools/ for interrogate) is not handed to its tool."""
    (repo / "app.py").write_text("x = 5\n")
    (repo / "tool.py").write_text("y = 5\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "two py changes")
    proc = _run(
        repo, "files", "--task", "ci:interrogate", "py", GAIA_PR_BASE="master",
        TASK_FILES_PATH=_task_files(repo, '{"ci:interrogate": ["app.py", "gone.py"]}'),
    )  # fmt: skip
    assert proc.stdout.split() == ["app.py"], proc.stderr


# scoped: one line runs a check over the changed files, the whole tree, or nothing.


def _scoped(repo: Path, *flags: str, **env: str) -> list[str]:
    proc = _run(
        repo,
        "scoped",
        *flags,
        "--",
        "bash",
        "-c",
        'printf "args:%s\\n" "$@"; printf "env:%s\\n" "${CHANGED_FILES:-}"',
        "_",
        **env,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.splitlines()


def test_scoped_appends_the_changed_files(repo: Path) -> None:
    (repo / "app.py").write_text("x = 3\n")
    _git(repo, "commit", "-aqm", "py change")
    out = _scoped(
        repo, "--task", "ci:ruff", "--ext", "py", GAIA_PR_BASE="master",
        TASK_FILES_PATH=_task_files(repo, '{"ci:ruff": ["app.py"]}'),
    )  # fmt: skip
    assert "args:app.py" in out


def test_scoped_hands_the_files_through_the_environment(repo: Path) -> None:
    (repo / "app.py").write_text("x = 4\n")
    _git(repo, "commit", "-aqm", "py change")
    out = _scoped(
        repo, "--task", "t", "--ext", "py", "--env", GAIA_PR_BASE="master",
        TASK_FILES_PATH=_task_files(repo, '{"t": ["app.py"]}'),
    )  # fmt: skip
    assert "env:app.py" in out and "args:app.py" not in out


def test_scoped_runs_the_whole_tree_on_a_full_scan(repo: Path) -> None:
    out = _scoped(
        repo, "--task", "ci:ruff", "--ext", "py", "--full", ". extra", GAIA_PR_BASE="master",
        TASK_FILES_PATH=_task_files(repo, '{"ci:ruff": "__FULL__"}'),
    )  # fmt: skip
    assert out[:2] == ["args:.", "args:extra"]


def test_scoped_runs_nothing_when_no_file_it_reads_changed(repo: Path) -> None:
    out = _scoped(
        repo,
        "--task",
        "t",
        "--ext",
        "ts",
        GAIA_PR_BASE="master",
        TASK_FILES_PATH=_task_files(repo, "{}"),
    )
    assert not [line for line in out if line.startswith("args:")]


def _local_files(repo: Path) -> list[str]:
    env = {k: v for k, v in GIT_ENV.items() if k != "GITHUB_ACTIONS"}
    proc = subprocess.run(
        ["bash", str(SCRIPT), "files", "py"],
        cwd=repo,
        env={**env, "GAIA_PR_BASE": "master"},
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.split()


def test_files_off_ci_counts_uncommitted_and_untracked_edits(repo: Path) -> None:
    """Regression: a local check missed an edit not yet committed, and CI then failed it."""
    (repo / "app.py").write_text("x = 2\n")
    (repo / "new.py").write_text("y = 1\n")
    assert _local_files(repo) == ["app.py", "new.py"]


def _origin_master(repo: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "origin/master"],
        check=True,
        env=GIT_ENV,
        capture_output=True,
        text=True,
    ).stdout


def test_files_off_ci_never_fetches_the_remote(repo: Path, tmp_path: Path) -> None:
    """A commit hook calls this on every commit; a network fetch there stalls it on a slow link."""
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(other))
    (other / "later.py").write_text("z = 1\n")
    _git(other, "add", "-A")
    _git(other, "commit", "-qm", "later")
    _git(other, "push", "-q", "origin", "master")
    # macOS ships no `timeout`, which would hide a fetch there; Linux has one.
    shims = tmp_path / "bin"
    shims.mkdir()
    (shims / "timeout").write_text('#!/bin/sh\nshift\nexec "$@"\n')
    (shims / "timeout").chmod(0o755)
    before = _origin_master(repo)

    env = {k: v for k, v in GIT_ENV.items() if k != "GITHUB_ACTIONS"}
    subprocess.run(
        ["bash", str(SCRIPT), "files", "py"],
        cwd=repo,
        env={**env, "GAIA_PR_BASE": "master", "PATH": f"{shims}:{GIT_ENV['PATH']}"},
        capture_output=True,
        text=True,
        check=True,
    )

    assert _origin_master(repo) == before


def test_files_in_ci_counts_only_the_commits(repo: Path) -> None:
    # A CI step that regenerated a tracked file did not change the PR.
    (repo / "app.py").write_text("x = 2\n")
    proc = _run(repo, "files", "py", GAIA_PR_BASE="master")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.split() == []


# shipped-base: a deploy that skipped as superseded is a green run that shipped
# nothing. Basing on it would drop its change from every later diff, so the
# base must never be later than the ci/shipped mark, and must never narrow.


def _commit(repo: Path, name: str) -> str:
    (repo / name).write_text(name)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", name)
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True,
        env=GIT_ENV,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _mark(repo: Path, sha: str) -> None:
    _git(repo, "push", "-qf", "origin", f"{sha}:refs/tags/ci/shipped")


def _shipped_base(
    repo: Path, tmp_path: Path, nx_base: str
) -> tuple[subprocess.CompletedProcess[str], str]:
    env_file = tmp_path / "github_env"
    env_file.write_text("")
    result = _run(repo, "shipped-base", NX_BASE=nx_base, GITHUB_ENV=str(env_file))
    return result, env_file.read_text()


def test_shipped_base_widens_past_a_green_run_that_shipped_nothing(
    repo: Path, tmp_path: Path
) -> None:
    shipped = _commit(repo, "shipped")
    _mark(repo, shipped)
    skipped = _commit(repo, "skipped-web-change")
    _commit(repo, "docs-only")
    result, env = _shipped_base(repo, tmp_path, skipped)
    assert result.returncode == 0, result.stderr
    assert env == f"NX_BASE={shipped}\n"


def test_shipped_base_never_narrows_the_base(repo: Path, tmp_path: Path) -> None:
    base = _commit(repo, "base")
    _mark(repo, _commit(repo, "shipped-later"))
    result, env = _shipped_base(repo, tmp_path, base)
    assert result.returncode == 0, result.stderr
    assert env == ""


def test_shipped_base_keeps_the_base_without_a_mark(repo: Path, tmp_path: Path) -> None:
    base = _commit(repo, "base")
    result, env = _shipped_base(repo, tmp_path, base)
    assert result.returncode == 0, result.stderr
    assert env == ""
    assert "No shipped mark" in result.stdout


def test_shipped_base_ignores_a_mark_off_this_history(repo: Path, tmp_path: Path) -> None:
    base = _commit(repo, "base")
    _git(repo, "checkout", "-qb", "rewritten", "master")
    _mark(repo, _commit(repo, "force-pushed-away"))
    _git(repo, "checkout", "-q", "feature")
    result, env = _shipped_base(repo, tmp_path, base)
    assert result.returncode == 0, result.stderr
    assert env == ""


def test_shipped_base_fails_when_the_mark_cannot_be_read(repo: Path, tmp_path: Path) -> None:
    base = _commit(repo, "base")
    _git(repo, "remote", "set-url", "origin", str(tmp_path / "unreachable.git"))
    result, env = _shipped_base(repo, tmp_path, base)
    assert result.returncode != 0
    assert "Shipped mark unreadable" in result.stdout
    assert env == ""


def test_base_rev_for_a_change_on_a_merge_group_is_the_commit_the_group_was_built_on(
    repo: Path,
) -> None:
    """Regression: regression-proof diffed a queued PR against master and charged it with #2288's tests."""
    ahead = _queue(repo)
    env = {"GAIA_PR_BASE": "master", "QUEUE_BASE_SHA": ahead}

    assert _run(repo, "base-rev", "--change", **env).stdout.strip() == ahead
    assert _run(repo, "base-rev", **env).stdout.strip() == "origin/master"


def test_a_base_refresh_with_no_timeout_command_fails_loudly(repo: Path, tmp_path: Path) -> None:
    """A runner without timeout cannot refresh the base, so the diff must stop, not widen silently."""
    proc = subprocess.run(
        ["bash", str(SCRIPT), "files", "py"],
        cwd=repo,
        env={
            **GIT_ENV,
            "PATH": _host_tools(tmp_path / "bin", timeout=False),
            "GITHUB_ACTIONS": "true",
            "GITHUB_BASE_REF": "master",
        },
        capture_output=True,
        text=True,
        check=False,
    )

    assert proc.returncode != 0
    assert "timeout" in proc.stderr


def _affected(repo: Path, tmp_path: Path, **env: str) -> str:
    """Run `affected` with nx_affected.py replaced by an echo of the range it was given."""
    bin_dir = tmp_path / "python"
    bin_dir.mkdir()
    stub = bin_dir / "python3"
    stub.write_text('#!/bin/sh\nshift\necho "$@"\n')
    stub.chmod(0o755)
    return subprocess.run(
        ["bash", str(SCRIPT), "affected"],
        cwd=repo,
        env={**GIT_ENV, "PATH": f"{bin_dir}:{GIT_ENV['PATH']}", **env},
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def test_a_dispatch_against_a_base_checks_only_what_the_branch_reaches(
    repo: Path, tmp_path: Path
) -> None:
    """Regression: `-f base=master` ran every job; eight such runs filled all 60 machines for an hour."""
    base = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True, env=GIT_ENV,
    ).stdout.strip()  # fmt: skip
    (repo / "app.py").write_text("x = 2\n")
    _git(repo, "commit", "-qam", "change")

    said = _affected(repo, tmp_path, CI_EVENT="workflow_dispatch", GAIA_PR_BASE="master")

    assert said == f"--base {base} --head HEAD"


def test_a_dispatch_with_no_base_checks_everything(repo: Path, tmp_path: Path) -> None:
    assert _affected(repo, tmp_path, CI_EVENT="workflow_dispatch") == "--all"


@pytest.mark.parametrize(
    ("env", "starts"),
    [
        pytest.param({}, False, id="names-nothing"),
        pytest.param({"QUEUE_BASE_REF": "master"}, False, id="names-only-a-base"),
        pytest.param({"ONLY_CHECKS": '["scan"]'}, False, id="no-base-to-diff-against"),
        pytest.param({"ONLY_CHECKS": '["scan"]', "QUEUE_BASE_REF": "master"}, True, id="named"),
        pytest.param({"ALL_CHECKS": "true"}, True, id="asks-for-everything"),
        pytest.param({"ALL_CHECKS": "false"}, False, id="the-input-left-at-its-default"),
    ],
)
def test_a_manual_run_names_the_checks_it_needs(
    repo: Path, env: dict[str, str], starts: bool
) -> None:
    """Full runs by hand took 62% of all machine time, and merges waited for machines."""
    proc = _run(repo, "manual-scope", **env)

    assert (proc.returncode == 0) is starts, proc.stdout
    if not starts:
        assert "-f base=master" in proc.stdout
