"""smoke-web.sh squirrel: a downloaded binary that is not the pinned build never runs."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import stat
import subprocess

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "smoke-web.sh"

GIT_LOCATION_VARIABLES = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
)


@pytest.fixture(autouse=True)
def _git_targets_the_temporary_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    # A hook or an agent runs these with GIT_DIR pointing at the invoking repo.
    for variable in GIT_LOCATION_VARIABLES:
        monkeypatch.delenv(variable, raising=False)


# Stands in for the release download: writes a binary that would leave a marker if run.
CURL_STUB = """\
#!/usr/bin/env bash
out=""
while [ "$#" -gt 0 ]; do
  case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac
done
printf '#!/usr/bin/env bash\\ntouch "%s"\\n' "$FAKE_STATE/ran" > "$out"
"""


def _run(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    curl = bin_dir / "curl"
    curl.write_text(CURL_STUB)
    curl.chmod(curl.stat().st_mode | stat.S_IEXEC)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "FAKE_STATE": str(tmp_path),
        "SQUIRREL_CACHE": str(tmp_path / "cache"),
    }
    return subprocess.run(
        ["bash", str(SCRIPT), *args], capture_output=True, text=True, env=env, check=False
    )


def test_a_download_that_misses_the_pinned_sha256_is_refused(tmp_path: Path) -> None:
    proc = _run(tmp_path, "squirrel")
    assert proc.returncode == 1
    assert "does not match its pinned sha256" in proc.stderr
    assert not (tmp_path / "ran").exists()
    assert [p.suffix for p in (tmp_path / "cache").rglob("squirrel-*")] == [".part"]


def test_a_cached_binary_that_was_swapped_is_downloaded_again_and_refused(tmp_path: Path) -> None:
    _run(tmp_path, "squirrel")
    cached = next((tmp_path / "cache").rglob("*.part"))
    swapped = cached.with_suffix("")
    swapped.write_text(f'#!/usr/bin/env bash\ntouch "{tmp_path}/ran"\n')
    swapped.chmod(0o755)
    proc = _run(tmp_path, "squirrel")
    assert proc.returncode == 1
    assert "does not match its pinned sha256" in proc.stderr
    assert not (tmp_path / "ran").exists()


def test_an_unknown_subcommand_prints_the_usage(tmp_path: Path) -> None:
    proc = _run(tmp_path, "nope")
    assert proc.returncode == 2
    assert "audit | squirrel | audit-build | diff-base | tighten | indexnow" in proc.stderr


def test_the_free_port_it_picks_is_digits_under_force_color() -> None:
    """Regression: run as an nx task (FORCE_COLOR set) the port came back ANSI-coloured and next start refused it."""
    (line,) = [
        ln for ln in SCRIPT.read_text().splitlines() if ln.strip().startswith('port="$(node -e')
    ]
    picker = line.strip().removeprefix('port="$(').removesuffix(')"')
    proc = subprocess.run(
        ["bash", "-c", picker],
        capture_output=True,
        text=True,
        env={**os.environ, "FORCE_COLOR": "1"},
        check=True,
    )
    assert proc.stdout.isdigit(), repr(proc.stdout)


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    ).stdout.strip()


def test_a_shallow_checkout_fetches_the_diff_history_without_file_contents(
    tmp_path: Path,
) -> None:
    origin = tmp_path / "origin"
    (origin / "scripts").mkdir(parents=True)
    shutil.copytree(SCRIPT.parent, origin / "scripts" / "ci")
    (origin / "page.txt").write_text("at the base\n")
    _git(origin, "init", "-q", "-b", "master")
    _git(origin, "config", "uploadpack.allowFilter", "true")
    _git(origin, "add", ".")
    _git(origin, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    base = _git(origin, "rev-parse", "HEAD")
    base_page = _git(origin, "rev-parse", "HEAD:page.txt")
    (origin / "page.txt").write_text("at the tip\n")
    _git(origin, "add", ".")
    _git(origin, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "head")
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", "--depth", "1", f"file://{origin}", str(clone))

    done = subprocess.run(
        ["bash", str(clone / "scripts/ci/smoke-web.sh"), "diff-base"],
        capture_output=True,
        text=True,
        env={**os.environ, "GAIA_PR_BASE": base, "GITHUB_ACTIONS": "true"},
        cwd=clone,
        check=False,
    )

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == base
    missing = _git(clone, "rev-list", "--objects", "--missing=print", base)
    assert f"?{base_page}" in missing.splitlines()
    assert _git(clone, "show", f"{base}:page.txt") == "at the base"
