"""dead-code reports what it found, not that it failed.

The lane had `upload-verdict` but emitted nothing of its own, so a red
dead-code check reached `mise ci:remote` as "the lane failed and has not
adopted the verdict contract — its reason is only in this job's log", with
none of the file:line vulture and knip had just printed.

The real scan needs vulture, pnpm and the whole workspace, so the tools are
stubbed on PATH here: what is under test is the script's reporting, which is
the part that was missing.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import time
from typing import Protocol

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "dead-code-check.sh"

VULTURE_FINDINGS = (
    "apps/api/app/services/x.py:41: unused function 'never_called' (60% confidence)\n"
    "apps/api/app/utils/y.py:7: unreachable code after 'return' (100% confidence)\n"
)
KNIP_FINDINGS = "Unused files (1)\napps/web/src/dead.tsx\n\nUnused exports (1)\nfoo  apps/web/src/live.ts:12:3\n"


def _stub(bin_dir: Path, name: str, body: str) -> None:
    path = bin_dir / name
    path.write_text(f"#!/usr/bin/env bash\n{body}\n")
    path.chmod(0o755)


class _Scan(Protocol):
    def __call__(
        self, *, vulture: str, knip: str, changed: str = "", vulture_status: int = 0
    ) -> tuple[subprocess.CompletedProcess[str], Path]: ...


@pytest.fixture
def run_scan(tmp_path: Path) -> _Scan:
    """Drive the real script with stubbed vulture/pnpm and a private verdict dir."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    verdicts = tmp_path / "verdicts"

    def run(
        *, vulture: str, knip: str, changed: str = "", vulture_status: int = 0
    ) -> tuple[subprocess.CompletedProcess[str], Path]:
        # The script calls `uv run … cached_vulture.py`; the stub ignores the argv.
        _stub(bin_dir, "uv", f"cat <<'EOF'\n{vulture}EOF\nexit {vulture_status}")
        # The script calls `pnpm exec knip …`; the stub ignores the argv and
        # exits 1 when it has findings, exactly as knip does.
        _stub(
            bin_dir, "pnpm", f"cat <<'EOF'\n{knip}EOF\n[ -n \"{knip.strip()}\" ] && exit 1\nexit 0"
        )
        env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "HOME": os.environ.get("HOME", "/tmp"),
            "GAIA_VERDICT_DIR": str(verdicts),
            "CHANGED_FILES": changed,
        }
        proc = subprocess.run(
            ["bash", str(SCRIPT), "--strict", "--verbose"],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        return proc, verdicts / "dead-code.json"

    return run


def test_a_red_scan_names_every_item_at_its_own_line(run_scan: _Scan) -> None:
    proc, path = run_scan(vulture=VULTURE_FINDINGS, knip=KNIP_FINDINGS)

    assert proc.returncode == 1, proc.stdout
    doc = json.loads(path.read_text())
    assert doc["lane"] == "dead-code"
    assert doc["status"] == "fail"
    assert "unused item(s)" in doc["summary"]
    located = {(f["file"], f["line"]) for f in doc["findings"]}
    assert ("apps/api/app/services/x.py", 41) in located
    assert ("apps/api/app/utils/y.py", 7) in located
    # knip's bare path rows get line 1; its `path:line:col` rows keep the line.
    assert ("apps/web/src/dead.tsx", 1) in located
    assert ("apps/web/src/live.ts", 12) in located
    assert any("never_called" in f["message"] for f in doc["findings"])
    assert doc["advice"], "a failing lane with no remediation is a log to go read"


def test_a_clean_scan_reports_a_pass_rather_than_nothing(run_scan: _Scan) -> None:
    """Silence is how a lane stops running without anybody noticing."""
    proc, path = run_scan(vulture="", knip="")

    assert proc.returncode == 0, proc.stdout
    doc = json.loads(path.read_text())
    assert doc["status"] == "pass"
    assert doc["findings"] == []


@pytest.mark.parametrize(
    ("changed", "left_out"),
    [("apps/web/src/a.ts\n", "vulture"), ("apps/api/app/gone.py\n", "knip")],
)
def test_only_the_changed_languages_scanner_runs(
    run_scan: _Scan, changed: str, left_out: str
) -> None:
    proc, path = run_scan(vulture=VULTURE_FINDINGS, knip=KNIP_FINDINGS, changed=changed)

    assert proc.returncode == 1, proc.stdout
    messages = [f["message"] for f in json.loads(path.read_text())["findings"]]
    assert messages
    assert not [m for m in messages if m.startswith(left_out)]


@pytest.mark.parametrize("changed", ["", "__FULL__\n", "a.ts\nb.py\n"])
def test_both_scanners_run_when_the_change_reaches_both_or_names_no_file(
    run_scan: _Scan, changed: str
) -> None:
    _, path = run_scan(vulture=VULTURE_FINDINGS, knip=KNIP_FINDINGS, changed=changed)

    messages = " ".join(f["message"] for f in json.loads(path.read_text())["findings"])
    assert "vulture" in messages
    assert "knip" in messages


def test_a_vulture_that_did_not_finish_is_not_a_clean_scan(run_scan: _Scan) -> None:
    proc, _ = run_scan(vulture="Traceback: boom\n", knip="", vulture_status=1)

    assert proc.returncode != 0
    assert "boom" in proc.stderr


def test_a_vulture_that_dies_takes_the_running_knip_with_it(tmp_path: Path) -> None:
    """The script left at once, and knip went on using the CPU behind it."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    _stub(bin_dir, "uv", f"until [ -e {tmp_path}/knip-runs ]; do sleep 0.1; done\nexit 1")
    _stub(bin_dir, "pnpm", f"touch {tmp_path}/knip-runs\nsleep 5\ntouch {tmp_path}/knip-finished")
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "TMPDIR": str(scratch)}
    env.pop("CHANGED_FILES", None)

    done = subprocess.run(
        ["bash", str(SCRIPT), "--strict"],
        env=env | {"GAIA_VERDICT_DIR": str(tmp_path / "verdicts")},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=60,
        check=False,
    )

    assert done.returncode != 0
    assert not list(scratch.glob("tmp.*"))
    time.sleep(6)
    assert not (tmp_path / "knip-finished").exists()
