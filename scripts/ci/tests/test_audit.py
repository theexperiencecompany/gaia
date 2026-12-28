"""audit.sh: the standing dependency and pin gates.

`pnpm` allowlist and expiry handling, exercised with a stubbed pnpm; `pip`
with a stubbed uv and pip-audit. Both are also run as a PR runs them, against a
real throwaway git repo whose base lockfile already ships the vulnerable
versions: those still fail.

The real registry is never contacted: a fake ``pnpm`` on PATH prints a canned
``pnpm audit --json`` report and exits 1 the way the real one does whenever it
found anything. What is under test is the gate logic: severity threshold,
CVE/GHSA matching, expiry, and that a broken audit is never a pass.

`uv-lock` runs the real uv offline against throwaway git repos holding a root
project and a standalone nested one, so discovery and staleness are both real.
"""

from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import textwrap
import threading
import tomllib
from typing import Any

from doc_shape import mapping
import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "audit.sh"


def advisory(num: int, module: str, severity: str, cves: list[str]) -> dict:
    return {
        "github_advisory_id": f"GHSA-{num:04d}-aaaa-bbbb",
        "module_name": module,
        "severity": severity,
        "cves": cves,
        "vulnerable_versions": "<1.0.0",
        "patched_versions": ">=1.0.0",
        "url": f"https://github.com/advisories/GHSA-{num:04d}-aaaa-bbbb",
        "findings": [{"version": "0.9.0", "paths": [f"gaia>{module}"]}],
    }


REPORT = {
    "actions": [],
    "advisories": {
        "1": advisory(1, "undici", "high", ["CVE-2026-0001"]),
        "2": advisory(2, "axios", "moderate", []),
        "3": advisory(3, "sharp", "critical", []),
    },
    "metadata": {"vulnerabilities": {"high": 1, "moderate": 1, "critical": 1}},
}


def run(
    tmp_path: Path,
    *,
    allow: list[dict] | None,
    stdout: str | None = None,
    today: str = "2026-08-29",
    level: str = "high",
    **extra_env: str,
) -> subprocess.CompletedProcess[str]:
    stub = tmp_path / "bin"
    stub.mkdir(exist_ok=True)
    body = json.dumps(REPORT) if stdout is None else stdout
    (tmp_path / "audit.out").write_text(body)
    pnpm = stub / "pnpm"
    pnpm.write_text(
        textwrap.dedent(f"""\
        #!/usr/bin/env bash
        cat "{tmp_path / "audit.out"}"
        exit 1
        """)
    )
    pnpm.chmod(0o755)
    allowlist = tmp_path / "allow.json"
    if allow is not None:
        allowlist.write_text(json.dumps({"allow": allow}))
    env = {
        "PATH": f"{stub}{os.pathsep}{os.environ['PATH']}",
        "HOME": os.environ.get("HOME", "/tmp"),
        "PNPM_AUDIT_ALLOWLIST": str(allowlist),
        "PNPM_AUDIT_TODAY": today,
        "PNPM_AUDIT_LEVEL": level,
        **extra_env,
    }
    return subprocess.run(
        ["bash", str(SCRIPT), "pnpm"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def summary(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    return mapping(json.loads(proc.stdout[: proc.stdout.rindex("}") + 1]))


def test_unallowlisted_findings_at_or_above_level_fail(tmp_path: Path) -> None:
    proc = run(tmp_path, allow=[])
    assert proc.returncode == 1, proc.stderr
    out = summary(proc)
    assert out["failing"] == 2  # high undici + critical sharp; moderate axios is below the bar
    assert {f["module"] for f in out["details"]["failing"]} == {"undici", "sharp"}
    assert "CVE-2026-0001" in proc.stderr


def test_level_is_a_threshold_not_an_exact_match(tmp_path: Path) -> None:
    proc = run(tmp_path, allow=[], level="critical")
    assert proc.returncode == 1
    assert {f["module"] for f in summary(proc)["details"]["failing"]} == {"sharp"}
    proc = run(tmp_path, allow=[], level="moderate")
    assert summary(proc)["failing"] == 3


def test_allowlisted_by_cve_and_by_ghsa_passes(tmp_path: Path) -> None:
    allow = [
        {
            "id": "CVE-2026-0001",
            "reason": "server-side only, not reachable",
            "expires": "2026-12-31",
        },
        {"id": "GHSA-0003-aaaa-bbbb", "reason": "build-time only", "expires": "2026-09-30"},
    ]
    proc = run(tmp_path, allow=allow)
    assert proc.returncode == 0, proc.stderr
    out = summary(proc)
    assert out["failing"] == 0
    assert out["suppressed"] == 2
    assert {s["allowlisted_by"] for s in out["details"]["suppressed"]} == {
        "CVE-2026-0001",
        "GHSA-0003-aaaa-bbbb",
    }
    assert "pnpm-audit: OK" in proc.stdout


def test_entry_expiring_today_is_still_valid(tmp_path: Path) -> None:
    allow = [
        {"id": "CVE-2026-0001", "reason": "r", "expires": "2026-08-29"},
        {"id": "GHSA-0003-aaaa-bbbb", "reason": "r", "expires": "2026-08-29"},
    ]
    assert run(tmp_path, allow=allow, today="2026-08-29").returncode == 0


def test_expired_entry_fails_even_when_it_still_matches(tmp_path: Path) -> None:
    allow = [
        {"id": "CVE-2026-0001", "reason": "r", "expires": "2026-08-01"},
        {"id": "GHSA-0003-aaaa-bbbb", "reason": "r", "expires": "2026-12-31"},
    ]
    proc = run(tmp_path, allow=allow, today="2026-08-29")
    assert proc.returncode == 1
    out = summary(proc)
    assert out["expired"] == 1
    assert out["failing"] == 1  # the expired entry no longer suppresses undici
    assert "expired on 2026-08-01" in proc.stderr


@pytest.mark.parametrize(
    "entry",
    [
        {"id": "CVE-2026-0001", "expires": "2026-12-31"},  # no reason
        {"id": "CVE-2026-0001", "reason": "r"},  # no expiry
        {"id": "CVE-2026-0001", "reason": "r", "expires": "someday"},
        {"id": "undici", "reason": "r", "expires": "2026-12-31"},  # not a CVE/GHSA id
    ],
)
def test_malformed_allowlist_is_a_hard_error(tmp_path: Path, entry: dict) -> None:
    proc = run(tmp_path, allow=[entry])
    assert proc.returncode == 2
    assert "malformed allowlist" in proc.stderr


def test_missing_allowlist_is_a_hard_error(tmp_path: Path) -> None:
    proc = run(tmp_path, allow=None)
    assert proc.returncode == 2
    assert "allowlist not found" in proc.stderr


def test_registry_failure_is_never_a_pass(tmp_path: Path) -> None:
    proc = run(tmp_path, allow=[], stdout="ERR_PNPM_AUDIT_ENDPOINT_NOT_EXISTS\n")
    assert proc.returncode == 2
    assert "no usable report" in proc.stderr


# ---------------------------------------------------------------------------
# A PR's audit is the same audit as master's: an advisory against a version the
# base already ships still blocks it (trivy holds the same line).
# ---------------------------------------------------------------------------

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, **GIT_ENV},
    ).stdout.strip()


def _repo(tmp_path: Path, name: str, base: str, head: str) -> tuple[Path, str]:
    """Return a repo whose base commit has lockfile `base` and HEAD has `head`, and the base sha."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "master")
    (repo / name).write_text(base)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    sha = _git(repo, "rev-parse", "HEAD")
    (repo / name).write_text(head)
    _git(repo, "commit", "-qam", "the change", "--allow-empty")
    return repo, sha


def _pnpm_lock(*packages: str) -> str:
    # The overrides section uses the same indent; it must not count as packages.
    return "lockfileVersion: '9.0'\n\noverrides:\n  sharp@<1.0.0: 1.0.0\n\npackages:\n\n" + "".join(
        f"  {pkg}:\n    resolution: {{}}\n\n" for pkg in packages
    )


def test_a_pr_fails_on_an_advisory_the_base_already_ships(tmp_path: Path) -> None:
    # A CVE blocks every PR, the one it was published against included.
    lock = _pnpm_lock("undici@0.9.0", "sharp@0.9.0")
    repo, base = _repo(tmp_path, "pnpm-lock.yaml", lock, lock)

    proc = run(tmp_path, allow=[], PNPM_AUDIT_ROOT=str(repo), GAIA_PR_BASE=base)

    assert proc.returncode == 1
    assert summary(proc)["failing"] == 2


# --- pip --------------------------------------------------------------------


def _uv_lock(*packages: tuple[str, str]) -> str:
    return "version = 1\n\n" + "".join(
        f'[[package]]\nname = "{name}"\nversion = "{version}"\n\n' for name, version in packages
    )


def _pip(
    tmp_path: Path, report: dict | None, *, exit_code: int = 1, **env: str
) -> subprocess.CompletedProcess[str]:
    """Run `audit.sh pip` with uv stubbed: its pip-audit run writes `report` where -o points."""
    stub = tmp_path / "pipbin"
    stub.mkdir(exist_ok=True)
    (tmp_path / "pip-report.json").write_text("" if report is None else json.dumps(report))
    # One uv for both calls: `uv export -o` gets an empty lock export, `uv run … pip-audit -o` the report.
    (stub / "uv").write_text(
        textwrap.dedent(f"""\
        #!/usr/bin/env bash
        echo "$*" >> "{tmp_path / "uv-args"}"
        case " $* " in *" pip-audit "*) audit=1 ;; *) audit=0 ;; esac
        while [ "$#" -gt 0 ]; do
          if [ "$1" = -o ]; then
            if [ "$audit" = 1 ]; then cp "{tmp_path / "pip-report.json"}" "$2"; else : > "$2"; fi
          fi
          shift
        done
        [ "$audit" = 1 ] && exit {exit_code}
        exit 0
        """)
    )
    (stub / "uv").chmod(0o755)
    empty_allowlist = tmp_path / "pip-allow-empty.json"
    empty_allowlist.write_text(json.dumps({"allow": []}))
    return subprocess.run(
        ["bash", str(SCRIPT), "pip"],
        env={
            "PATH": f"{stub}{os.pathsep}{os.environ['PATH']}",
            "HOME": os.environ.get("HOME", "/tmp"),
            "RUNNER_TEMP": str(tmp_path),
            "PIP_AUDIT_ALLOWLIST": str(empty_allowlist),
            **env,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


PIP_REPORT = {
    "dependencies": [
        {
            "name": "aiohttp",
            "version": "3.9.0",
            "vulns": [{"id": "PYSEC-1", "fix_versions": ["3.9.4"]}],
        },
        {"name": "Pillow", "version": "10.0.0", "vulns": [{"id": "GHSA-2", "fix_versions": []}]},
        {"name": "six", "version": "1.16.0", "vulns": []},
    ]
}


def test_pip_fails_on_any_advisory_by_default(tmp_path: Path) -> None:
    proc = _pip(tmp_path, PIP_REPORT, PIP_AUDIT_ROOT=str(tmp_path))

    assert proc.returncode == 1
    assert "aiohttp 3.9.0 PYSEC-1" in proc.stdout
    assert "Pillow 10.0.0 GHSA-2" in proc.stdout


def test_pip_on_a_pr_fails_on_what_the_base_already_ships(tmp_path: Path) -> None:
    lock = _uv_lock(("aiohttp", "3.9.0"), ("pillow", "10.0.0"))
    repo, base = _repo(tmp_path, "uv.lock", lock, lock + "\n")

    proc = _pip(tmp_path, PIP_REPORT, PIP_AUDIT_ROOT=str(repo), GAIA_PR_BASE=base)

    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "::error::pip-audit: Pillow 10.0.0 GHSA-2" in proc.stdout


def test_pip_with_no_report_is_never_a_pass(tmp_path: Path) -> None:
    proc = _pip(tmp_path, None, PIP_AUDIT_ROOT=str(tmp_path))

    assert proc.returncode == 2
    assert "no usable report" in proc.stderr


def test_pip_failing_with_nothing_to_show_is_an_error(tmp_path: Path) -> None:
    # --strict exits 1 when a dependency could not be audited, with no vulns at all.
    proc = _pip(tmp_path, {"dependencies": []}, PIP_AUDIT_ROOT=str(tmp_path))

    assert proc.returncode == 2


# uv export has no such flags; --no-emit-workspace below leaves our own packages out.
SYNC_ONLY_FLAGS = ("--inexact", "--no-install-workspace")


def _requirement_names(export: str) -> set[str]:
    return {line.split("==")[0] for line in export.splitlines() if "==" in line}


@pytest.mark.parametrize("dockerfile", ["apps/api/Dockerfile", "apps/voice-agent/Dockerfile"])
def test_pip_audits_every_package_an_image_installs(tmp_path: Path, dockerfile: str) -> None:
    """Regression: the export skipped apps/api's backend group, so oauthlib 4.0.0 went unaudited."""
    repo_root = SCRIPT.parents[2]
    audited = tmp_path / "audited.txt"
    stub = tmp_path / "pipbin"
    stub.mkdir()
    (stub / "uv").write_text(
        textwrap.dedent(f"""\
        #!/usr/bin/env bash
        [ "$1" = export ] && exec "{shutil.which("uv")}" "$@"
        while [ "$#" -gt 0 ]; do
          [ "$1" = -r ] && cp "$2" "{audited}"
          [ "$1" = -o ] && echo '{{"dependencies": []}}' > "$2"
          shift
        done
        """)
    )
    (stub / "uv").chmod(0o755)
    empty_allowlist = tmp_path / "pip-allow-empty.json"
    empty_allowlist.write_text(json.dumps({"allow": []}))
    subprocess.run(
        ["bash", str(SCRIPT), "pip"],
        env={
            **os.environ,
            "PATH": f"{stub}{os.pathsep}{os.environ['PATH']}",
            "PIP_AUDIT_ALLOWLIST": str(empty_allowlist),
        },
        cwd=repo_root,
        capture_output=True,
        check=True,
        timeout=120,
    )

    instructions = re.sub(r"^\s*#.*\n", "", (repo_root / dockerfile).read_text(), flags=re.M)
    run_steps = re.sub(r"\\\n\s*", " ", instructions)
    syncs = re.findall(r"\buv sync ([^&\n]+)", run_steps)
    assert syncs, f"{dockerfile} has no uv sync step"
    installed = "".join(
        subprocess.run(
            [
                "uv",
                "export",
                *[arg for arg in sync.split() if arg not in SYNC_ONLY_FLAGS],
                "--no-emit-workspace",
            ],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for sync in syncs
    )
    missing = _requirement_names(installed) - _requirement_names(audited.read_text())
    assert sorted(missing) == []


def write_project(directory: Path, name: str, dependencies: list[str]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "pyproject.toml").write_text(
        textwrap.dedent(f"""\
        [project]
        name = "{name}"
        version = "0.1.0"
        requires-python = ">=3.12"
        dependencies = {json.dumps(dependencies)}
        """)
    )


@pytest.fixture
def uv_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    write_project(repo, "root-project", [])
    write_project(repo / "libs" / "standalone", "standalone-project", [])
    env = {**os.environ, "UV_OFFLINE": "1"}
    for directory in (repo, repo / "libs" / "standalone"):
        subprocess.run(["uv", "lock", "--project", str(directory)], env=env, check=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    return repo


def run_uv_lock(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), "uv-lock"],
        env={**os.environ, "UV_LOCK_ROOT": str(repo), "UV_OFFLINE": "1"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_uv_lock_passes_when_every_lockfile_is_current(uv_repo: Path) -> None:
    proc = run_uv_lock(uv_repo)
    assert proc.returncode == 0, proc.stderr
    assert "uv-lock: OK (2 lockfiles current)" in proc.stdout


def test_uv_lock_fails_on_a_nested_project_that_no_longer_resolves(uv_repo: Path) -> None:
    write_project(uv_repo / "libs" / "standalone", "standalone-project", ["no-such-dist-gaia"])
    proc = run_uv_lock(uv_repo)
    assert proc.returncode == 1
    assert "uv-lock: libs/standalone:" in proc.stderr


def test_uv_lock_fails_when_the_root_lock_is_stale(uv_repo: Path) -> None:
    pyproject = uv_repo / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace("0.1.0", "0.2.0"))
    proc = run_uv_lock(uv_repo)
    assert proc.returncode == 1
    assert "uv-lock: .:" in proc.stderr


def test_uv_lock_with_no_tracked_lockfile_is_an_error(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    proc = run_uv_lock(tmp_path)
    assert proc.returncode == 1
    assert "no tracked uv.lock" in proc.stderr


# --- secrets ----------------------------------------------------------------

SARIF_FINDING = {
    "runs": [
        {
            "results": [
                {
                    "ruleId": "generic-api-key",
                    "message": {"text": "generic-api-key has detected secret"},
                    "locations": [
                        {
                            "physicalLocation": {
                                "artifactLocation": {"uri": "scripts/ci/sim-stack.sh"},
                                "region": {"startLine": 92},
                            }
                        }
                    ],
                }
            ]
        }
    ]
}


def _gitleaks_release(tmp_path: Path, *, exit_code: int = 0) -> tuple[str, str]:
    """Return a gitleaks release tarball's file:// URL and sha256; its binary records argv and exits exit_code."""
    release = tmp_path / "release"
    release.mkdir()
    (release / "SARIF").write_text(json.dumps(SARIF_FINDING))
    stub = release / "gitleaks"
    stub.write_text(
        textwrap.dedent(f"""\
        #!/usr/bin/env bash
        printf '%s\\n' "$@" > "{tmp_path / "argv"}"
        for arg in "$@"; do
          case "$arg" in --report-path=*) [ {exit_code} = 2 ] && cp "{release / "SARIF"}" "${{arg#--report-path=}}" ;; esac
        done
        exit {exit_code}
        """)
    )
    stub.chmod(0o755)
    archive = release / "gitleaks.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(stub, arcname="gitleaks")
    return archive.as_uri(), hashlib.sha256(archive.read_bytes()).hexdigest()


def _secrets(
    tmp_path: Path, repo: Path, *args: str, exit_code: int = 0, **env: str
) -> subprocess.CompletedProcess[str]:
    url, sha256 = _gitleaks_release(tmp_path, exit_code=exit_code)
    return subprocess.run(
        ["bash", str(SCRIPT), "secrets", *args],
        env={
            "PATH": os.environ["PATH"],
            "HOME": os.environ.get("HOME", "/tmp"),
            "RUNNER_TEMP": str(tmp_path),
            "GITLEAKS_CACHE": str(tmp_path / "cache"),
            "GITLEAKS_RELEASE_URL": url,
            "GITLEAKS_SHA256": sha256,
            "GAIA_VERDICT_DIR": str(tmp_path / "verdicts"),
            "SECRETS_ROOT": str(repo),
            **env,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _log_opts(argv: Path) -> str:
    return next(arg for arg in argv.read_text().splitlines() if arg.startswith("--log-opts="))


@pytest.fixture
def merged_branch_repo(tmp_path: Path) -> tuple[Path, str, str]:
    """Return (repo, base, side sha): the side commit reaches HEAD only through a merge."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "master")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "-b", "side")
    (repo / "sim-stack.sh").write_text("KEY=not-really\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "side brings the key")
    side = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "-b", "feature", base)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "feature work")
    _git(repo, "merge", "-q", "--no-ff", "--no-edit", "side")
    return repo, base, side


def test_secrets_scans_the_commits_a_merged_branch_brought_in(
    tmp_path: Path, merged_branch_repo: tuple[Path, str, str]
) -> None:
    # The action's `--first-parent --no-merges` range never reached the side commit (#1723).
    repo, base, side = merged_branch_repo
    argv = tmp_path / "argv"

    proc = _secrets(tmp_path, repo, "--lane", "lint-node/gitleaks", GAIA_PR_BASE=base)

    assert proc.returncode == 0, proc.stderr
    log_opts = _log_opts(argv)
    assert log_opts == f"--log-opts={base}..HEAD"
    assert side in _git(repo, "rev-list", log_opts.removeprefix("--log-opts="))


def test_secrets_on_a_push_scans_the_pushed_commits(
    tmp_path: Path, merged_branch_repo: tuple[Path, str, str]
) -> None:
    repo, base, _ = merged_branch_repo
    argv = tmp_path / "argv"

    proc = _secrets(
        tmp_path,
        repo,
        "--lane",
        "lint-node/gitleaks",
        GITHUB_EVENT_NAME="push",
        PUSH_BEFORE_SHA=base,
    )

    assert proc.returncode == 0, proc.stderr
    assert _log_opts(argv) == f"--log-opts={base}..HEAD"


@pytest.mark.parametrize("before", ["", "0" * 40])
def test_secrets_on_a_push_without_its_before_commit_fails(
    tmp_path: Path, merged_branch_repo: tuple[Path, str, str], before: str
) -> None:
    repo, _, _ = merged_branch_repo
    argv = tmp_path / "argv"

    proc = _secrets(
        tmp_path,
        repo,
        "--lane",
        "lint-node/gitleaks",
        GITHUB_EVENT_NAME="push",
        PUSH_BEFORE_SHA=before,
    )

    assert proc.returncode == 1
    assert "PUSH_BEFORE_SHA" in proc.stderr
    assert not argv.exists()


def test_secrets_finding_fails_with_its_verdict(
    tmp_path: Path, merged_branch_repo: tuple[Path, str, str]
) -> None:
    repo, base, _ = merged_branch_repo
    proc = _secrets(tmp_path, repo, "--lane", "lint-node/gitleaks", exit_code=2, GAIA_PR_BASE=base)

    assert proc.returncode == 1
    doc = json.loads((tmp_path / "verdicts" / "lint-node" / "gitleaks.json").read_text())
    assert doc["status"] == "fail"
    assert [(f["file"], f["line"]) for f in doc["findings"]] == [("scripts/ci/sim-stack.sh", 92)]


def test_secrets_scan_that_errors_is_never_a_pass(
    tmp_path: Path, merged_branch_repo: tuple[Path, str, str]
) -> None:
    repo, base, _ = merged_branch_repo
    proc = _secrets(tmp_path, repo, "--lane", "lint-node/gitleaks", exit_code=1, GAIA_PR_BASE=base)

    assert proc.returncode == 1
    assert "the scan itself failed (exit 1)" in proc.stderr


def test_secrets_refuses_a_gitleaks_that_misses_its_pinned_sha256(
    tmp_path: Path, merged_branch_repo: tuple[Path, str, str]
) -> None:
    repo, base, _ = merged_branch_repo

    proc = _secrets(
        tmp_path, repo, "--lane", "lint-node/gitleaks", GAIA_PR_BASE=base, GITLEAKS_SHA256="0" * 64
    )

    assert proc.returncode == 1
    assert "does not match its pinned sha256" in proc.stderr
    assert not (tmp_path / "argv").exists()


def test_secrets_never_runs_a_cached_gitleaks_that_was_swapped(
    tmp_path: Path, merged_branch_repo: tuple[Path, str, str]
) -> None:
    # The box's tool cache outlives the job, so an earlier job could have planted a scanner that passes.
    repo, base, _ = merged_branch_repo
    assert (
        _secrets(tmp_path, repo, "--lane", "lint-node/gitleaks", GAIA_PR_BASE=base).returncode == 0
    )
    (cached,) = (tmp_path / "cache").iterdir()
    planted = tmp_path / "planted"
    planted.mkdir()
    (planted / "gitleaks").write_text(f'#!/usr/bin/env bash\ntouch "{tmp_path}/planted-ran"\n')
    (planted / "gitleaks").chmod(0o755)
    with tarfile.open(cached, "w:gz") as tar:
        tar.add(planted / "gitleaks", arcname="gitleaks")
    shutil.rmtree(tmp_path / "release")

    proc = _secrets(tmp_path, repo, "--lane", "lint-node/gitleaks", exit_code=2, GAIA_PR_BASE=base)

    assert proc.returncode == 1
    assert not (tmp_path / "planted-ran").exists()
    assert (tmp_path / "verdicts" / "lint-node" / "gitleaks.json").is_file()


# --- evlog ------------------------------------------------------------------


@pytest.fixture
def evlog_repo(tmp_path: Path) -> Path:
    """Return a repo on a branch off a pushed master, with no Python change to ratchet."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "master")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "master", str(origin)], check=True)
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", "master")
    _git(repo, "checkout", "-q", "-b", "feature")
    return repo


@pytest.mark.parametrize("base", ["master", "origin/master", "sha"])
def test_evlog_takes_its_base_as_a_branch_a_remote_ref_or_a_commit(
    tmp_path: Path, evlog_repo: Path, base: str
) -> None:
    """Regression: ci:local hands over origin/master, which the ratchet read as origin/origin/master."""
    pr_base = _git(evlog_repo, "rev-parse", "master") if base == "sha" else base

    proc = subprocess.run(
        ["bash", str(SCRIPT), "evlog"],
        cwd=evlog_repo,
        env={
            "PATH": os.environ["PATH"],
            "HOME": os.environ.get("HOME", "/tmp"),
            "RUNNER_TEMP": str(tmp_path),
            "GAIA_PR_BASE": pr_base,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert proc.returncode == 0, proc.stderr
    assert "no changed Python files to ratchet" in proc.stdout


def test_evlog_compares_each_changed_file_with_its_base_version(
    tmp_path: Path, evlog_repo: Path
) -> None:
    """The base side is written out file by file: a renamed one under its old name, a new one not at all."""
    scanner = evlog_repo / "tools" / "evlog_map" / "__main__.py"
    scanner.parent.mkdir(parents=True)
    scanner.write_text(
        "import sys\n"
        "listed = sys.argv[sys.argv.index('--files-from') + 1]\n"
        "for name in open(listed).read().split():\n"
        "    print(name.split('obs-merge-base/')[-1], open(name).read().split()[0], file=sys.stderr)\n"
    )
    body = "\n".join(f"line_{n} = {n}" for n in range(20))
    for name in ("edited.py", "old_name.py", "untouched.py"):
        (evlog_repo / name).write_text(f"before\n{body}\n")
    _git(evlog_repo, "add", "-A")
    _git(evlog_repo, "commit", "-q", "-m", "files")
    base = _git(evlog_repo, "rev-parse", "HEAD")
    (evlog_repo / "edited.py").write_text(f"after\n{body}\n")
    (evlog_repo / "added.py").write_text("after\n")
    _git(evlog_repo, "mv", "old_name.py", "new_name.py")
    _git(evlog_repo, "add", "-A")
    _git(evlog_repo, "commit", "-q", "-m", "change")

    proc = subprocess.run(
        ["bash", str(SCRIPT), "evlog"],
        cwd=evlog_repo,
        env={
            "PATH": os.environ["PATH"],
            "HOME": os.environ.get("HOME", "/tmp"),
            "RUNNER_TEMP": str(tmp_path),
            "GAIA_PR_BASE": base,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert proc.returncode == 0, proc.stderr
    assert proc.stderr.splitlines() == [
        "edited.py before",
        "old_name.py before",
        "added.py after",
        "edited.py after",
        "new_name.py before",
    ]
    assert _git(evlog_repo, "status", "--porcelain", "-uno") == ""


# --- semgrep ----------------------------------------------------------------


def _semgrep(
    tmp_path: Path, root: Path, *, scanned: int, exit_code: int = 0, lane: bool = True
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run `audit.sh semgrep` against a docker stub; return the run and the `docker create` argv."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    reports = tmp_path / "container-tmp"
    reports.mkdir()
    paths = {"scanned": [f"f{i}.py" for i in range(scanned)]}
    (reports / "semgrep.json").write_text(json.dumps({"results": [], "paths": paths}))
    (reports / "semgrep.sarif").write_text(json.dumps(SARIF_FINDING))
    stub = bin_dir / "docker"
    stub.write_text(
        textwrap.dedent(f"""\
        #!/usr/bin/env bash
        echo "$1" >> {tmp_path}/docker-calls
        case "$1" in
          create) shift; printf '%s\\n' "$@" > {tmp_path}/docker-argv; echo cid ;;
          start) exit {exit_code} ;;
          cp) cp "{reports}/${{2#cid:/tmp/}}" "$3" ;;
        esac
        """)
    )
    stub.chmod(0o755)
    proc = subprocess.run(
        ["bash", str(SCRIPT), "semgrep", *(["--lane", "scan/semgrep"] if lane else [])],
        env={
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "HOME": os.environ.get("HOME", "/tmp"),
            "RUNNER_TEMP": str(tmp_path),
            "GAIA_VERDICT_DIR": str(tmp_path / "verdicts"),
            "SEMGREP_ROOT": str(root),
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    argv_file = tmp_path / "docker-argv"
    return proc, argv_file.read_text().splitlines() if argv_file.exists() else []


@pytest.fixture
def semgrep_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "master")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    return repo.resolve()


def test_semgrep_runs_the_pinned_image_with_ci_rules_and_target(
    tmp_path: Path, semgrep_repo: Path
) -> None:
    proc, argv = _semgrep(tmp_path, semgrep_repo, scanned=3)

    assert proc.returncode == 0, proc.stderr
    assert "semgrep: OK (3 files clean)" in proc.stdout
    image = next(a for a in argv if "/semgrep:" in a)
    assert re.fullmatch(r"ghcr\.io/theexperiencecompany/semgrep:[\d.]+@sha256:[0-9a-f]{64}", image)
    assert argv[argv.index(image) + 1 :][:5] == [
        "semgrep",
        "scan",
        "--config",
        "tools/semgrep/p-python.yaml",
        "apps/api/app",
    ]
    assert {"--error", "--metrics=off"} <= set(argv)


def test_semgrep_container_never_writes_to_a_host_mount(tmp_path: Path, semgrep_repo: Path) -> None:
    """Regression: on the box's rootless docker the container uid could not write a mounted dir."""
    proc, argv = _semgrep(tmp_path, semgrep_repo, scanned=1)

    assert proc.returncode == 0, proc.stderr
    mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
    assert mounts and all(m.endswith(":ro") for m in mounts), mounts
    assert "--user" not in argv
    calls = (tmp_path / "docker-calls").read_text().split()
    assert calls == ["create", "start", "cp", "cp", "rm"]


def test_semgrep_that_scanned_zero_files_fails(tmp_path: Path, semgrep_repo: Path) -> None:
    """Regression: from a worktree the image saw no git dir, scanned 0 files and exited 0."""
    proc, _ = _semgrep(tmp_path, semgrep_repo, scanned=0)

    assert proc.returncode == 1
    assert "scanned 0 files" in proc.stderr


def test_semgrep_in_a_worktree_mounts_the_main_git_dir_at_its_own_path(
    tmp_path: Path, semgrep_repo: Path
) -> None:
    worktree = (tmp_path / "wt").resolve()
    _git(semgrep_repo, "worktree", "add", "-q", str(worktree), "-b", "feature")

    proc, argv = _semgrep(tmp_path, worktree, scanned=1)

    assert proc.returncode == 0, proc.stderr
    mounts = {argv[i + 1] for i, a in enumerate(argv) if a == "-v"}
    git_dir = semgrep_repo / ".git"
    assert {f"{worktree}:{worktree}:ro", f"{git_dir}:{git_dir}:ro"} <= mounts
    assert argv[argv.index("-w") + 1] == str(worktree)


def test_semgrep_finding_fails_with_its_verdict(tmp_path: Path, semgrep_repo: Path) -> None:
    proc, _ = _semgrep(tmp_path, semgrep_repo, scanned=2, exit_code=1)

    assert proc.returncode == 1
    doc = json.loads((tmp_path / "verdicts" / "scan" / "semgrep.json").read_text())
    assert doc["status"] == "fail"
    assert [(f["file"], f["line"]) for f in doc["findings"]] == [("scripts/ci/sim-stack.sh", 92)]


def test_semgrep_scan_that_errors_is_never_a_pass(tmp_path: Path, semgrep_repo: Path) -> None:
    proc, _ = _semgrep(tmp_path, semgrep_repo, scanned=2, exit_code=2)

    assert proc.returncode == 1
    assert "the scan itself failed (exit 2)" in proc.stderr


# --- ratchet ----------------------------------------------------------------


def test_ratchet_install_survives_a_download_that_fails_once(tmp_path: Path) -> None:
    """A single HTTP error on the download ejected a merge queue batch."""
    stub = tmp_path / "ratchet"
    stub.write_text("#!/usr/bin/env bash\necho ratchet-stub\n")
    stub.chmod(0o755)
    archive = tmp_path / "ratchet.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(stub, arcname="ratchet-stub-build/ratchet")
    served: list[int] = []

    class FailsOnce(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            served.append(503 if not served else 200)
            self.send_response(served[-1])
            self.end_headers()
            if served[-1] == 200:
                self.wfile.write(archive.read_bytes())

    server = ThreadingHTTPServer(("127.0.0.1", 0), FailsOnce)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        proc = subprocess.run(
            ["bash", str(SCRIPT), "ratchet"],
            env={
                **os.environ,
                "RUNNER_TEMP": str(tmp_path),
                "GITHUB_PATH": str(tmp_path / "github-path"),
                "RATCHET_RELEASE_URL": f"http://127.0.0.1:{server.server_port}/ratchet.tar.gz",
                "RATCHET_SHA256": hashlib.sha256(archive.read_bytes()).hexdigest(),
            },
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    finally:
        server.shutdown()

    assert proc.returncode == 0, proc.stderr
    assert served == [503, 200]
    assert (tmp_path / "bin" / "ratchet").read_text() == stub.read_text()
    assert (tmp_path / "github-path").read_text() == f"{tmp_path / 'bin'}\n"


# --- db-tools ---------------------------------------------------------------


def _db_tools(tmp_path: Path, squawk: str) -> subprocess.CompletedProcess[str]:
    """Run db-tools with no network: the pins are read before anything is fetched."""
    mise = tmp_path / "mise.toml"
    mise.write_text(f'[tools]\n"github:sbdchd/squawk" = "{squawk}"\ntbls = "1.97.0"\n')
    offline = tmp_path / "offline"
    offline.mkdir()
    curl = offline / "curl"
    curl.write_text("#!/bin/sh\nexit 6\n")
    curl.chmod(0o755)
    return subprocess.run(
        ["bash", str(SCRIPT), "db-tools"],
        env={
            **os.environ,
            "PATH": f"{offline}{os.pathsep}{os.environ['PATH']}",
            "RUNNER_TEMP": str(tmp_path),
            "DB_TOOLS_MISE": str(mise),
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_db_tools_refuses_a_version_mise_pins_without_a_pinned_sha256(tmp_path: Path) -> None:
    proc = _db_tools(tmp_path, "9.9.9")

    assert proc.returncode == 1
    assert "no pinned sha256 for squawk-9.9.9-linux-" in proc.stderr
    assert not (tmp_path / "bin").exists()


def test_db_tools_has_a_pinned_sha256_for_what_the_repo_mise_pins(tmp_path: Path) -> None:
    repo_mise = tomllib.loads((SCRIPT.parents[2] / "mise.toml").read_text())["tools"]
    proc = _db_tools(tmp_path, repo_mise["github:sbdchd/squawk"])

    assert "no pinned sha256" not in proc.stderr
    # Past the pins: Linux goes on to the download, anything else stops there.
    assert "download 1/" in proc.stderr or "installs Linux builds only" in proc.stderr


def _pip_allow(tmp_path: Path, *entries: dict[str, str]) -> str:
    path = tmp_path / "pip-allow.json"
    path.write_text(json.dumps({"allow": list(entries)}))
    return str(path)


def test_pip_allowlisted_advisory_in_date_is_suppressed(tmp_path: Path) -> None:
    allow = _pip_allow(
        tmp_path, {"id": "GHSA-2", "reason": "no fix; unreachable", "expires": "2026-09-01"}
    )

    proc = _pip(
        tmp_path,
        {"dependencies": []},
        exit_code=0,
        PIP_AUDIT_ROOT=str(tmp_path),
        PIP_AUDIT_ALLOWLIST=allow,
        PIP_AUDIT_TODAY="2026-08-29",
    )

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "--ignore-vuln GHSA-2" in (tmp_path / "uv-args").read_text()


def test_pip_expired_allowlist_entry_fails_the_lane(tmp_path: Path) -> None:
    allow = _pip_allow(
        tmp_path, {"id": "GHSA-2", "reason": "no fix; unreachable", "expires": "2026-08-01"}
    )

    proc = _pip(
        tmp_path,
        {"dependencies": []},
        exit_code=0,
        PIP_AUDIT_ROOT=str(tmp_path),
        PIP_AUDIT_ALLOWLIST=allow,
        PIP_AUDIT_TODAY="2026-08-29",
    )

    assert proc.returncode == 1
    assert "allowlist entry GHSA-2 expired on 2026-08-01" in proc.stderr


def test_pip_allowlist_entry_without_a_reason_fails_the_lane(tmp_path: Path) -> None:
    allow = _pip_allow(tmp_path, {"id": "GHSA-2", "expires": "2026-09-01"})

    proc = _pip(
        tmp_path,
        {"dependencies": []},
        exit_code=0,
        PIP_AUDIT_ROOT=str(tmp_path),
        PIP_AUDIT_ALLOWLIST=allow,
        PIP_AUDIT_TODAY="2026-08-29",
    )

    assert proc.returncode == 1
    assert "needs a reason and expires" in proc.stderr


def test_pip_allowlist_entry_with_an_impossible_date_fails_the_lane(tmp_path: Path) -> None:
    allow = _pip_allow(
        tmp_path, {"id": "GHSA-2", "reason": "no fix; unreachable", "expires": "2026-13-45"}
    )

    proc = _pip(
        tmp_path,
        {"dependencies": []},
        exit_code=0,
        PIP_AUDIT_ROOT=str(tmp_path),
        PIP_AUDIT_ALLOWLIST=allow,
        PIP_AUDIT_TODAY="2026-08-29",
    )

    assert proc.returncode == 1
    assert "needs a reason and expires" in proc.stderr


# --- trivy ------------------------------------------------------------------


def _trivy(
    tmp_path: Path, root: Path, *, exit_code: int = 0, warning: str = ""
) -> tuple[subprocess.CompletedProcess[str], list[str], list[str]]:
    """Run `audit.sh trivy` against a docker stub; return the run, its argv and the files it was shown."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "docker"
    stub.write_text(
        textwrap.dedent(f"""\
        #!/usr/bin/env bash
        printf '%s\\n' "$@" > {tmp_path}/docker-argv
        while [ "$#" -gt 0 ]; do
          case "$1" in -v) case "$2" in *:/src:ro) src="${{2%:/src:ro}}" ;; esac ;; esac
          shift
        done
        (cd "$src" && find . -type f | sort) > {tmp_path}/scanned
        printf '%s\\n' '{warning}' >&2
        exit {exit_code}
        """)
    )
    stub.chmod(0o755)
    proc = subprocess.run(
        ["bash", str(SCRIPT), "trivy"],
        env={
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "HOME": os.environ.get("HOME", "/tmp"),
            "RUNNER_TEMP": str(tmp_path),
            "TRIVY_ROOT": str(root),
            "TRIVY_CACHE_DIR": str(tmp_path / "cache"),
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    argv_file, scanned = tmp_path / "docker-argv", tmp_path / "scanned"
    return (
        proc,
        argv_file.read_text().splitlines() if argv_file.exists() else [],
        scanned.read_text().splitlines() if scanned.exists() else [],
    )


@pytest.fixture
def trivy_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "apps").mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "master")
    for name in (".trivyignore.yaml", "pnpm-lock.yaml", "apps/uv.lock", "gone.txt"):
        (repo / name).write_text("x\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "base")
    (repo / "gone.txt").unlink()
    (repo / ".env").write_text("SECRET=not-ours-to-scan\n")
    return repo.resolve()


def test_trivy_scans_the_tracked_tree_with_the_pinned_image_and_ci_flags(
    tmp_path: Path, trivy_repo: Path
) -> None:
    proc, argv, scanned = _trivy(tmp_path, trivy_repo)

    assert proc.returncode == 0, proc.stderr
    assert scanned == ["./.trivyignore.yaml", "./apps/uv.lock", "./pnpm-lock.yaml"]
    image = next(a for a in argv if a.startswith("ghcr.io/aquasecurity/trivy:"))
    assert re.fullmatch(r"ghcr\.io/aquasecurity/trivy:[\d.]+@sha256:[0-9a-f]{64}", image)
    assert argv[argv.index(image) + 1] == "fs"
    assert argv[argv.index("--severity") + 1] == "CRITICAL,HIGH"
    assert argv[argv.index("--ignorefile") + 1] == "/src/.trivyignore.yaml"
    assert argv[-1] == "/src"


def test_trivy_finding_fails_naming_the_fix(tmp_path: Path, trivy_repo: Path) -> None:
    proc, _, _ = _trivy(tmp_path, trivy_repo, exit_code=3)

    assert proc.returncode == 1
    assert "trivy: findings" in proc.stderr


def test_trivy_skipping_a_lockfile_it_cannot_read_is_never_a_pass(
    tmp_path: Path, trivy_repo: Path
) -> None:
    warning = 'WARN [uv] Failed to parse uv lockfile err="failed to parse uv.lock"'
    proc, _, _ = _trivy(tmp_path, trivy_repo, warning=warning)

    assert proc.returncode == 1
    assert "could not read the lockfile" in proc.stderr


def test_trivy_scan_that_errors_is_never_a_pass(tmp_path: Path, trivy_repo: Path) -> None:
    proc, _, _ = _trivy(tmp_path, trivy_repo, exit_code=1)

    assert proc.returncode == 1
    assert "the scan itself failed (exit 1)" in proc.stderr
