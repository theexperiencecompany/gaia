"""Biome stays small on one file, and the import-cycle scan it no longer does there still fails a PR."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from lib import nx_affected

ROOT = Path(__file__).resolve().parents[3]
BIOME = ROOT / "node_modules" / ".bin" / "biome"
CHECKED = "apps/web/src/lib/analytics.ts"
LIMIT_MB = 200
# getrusage reports the peak in bytes on macOS and in kilobytes on Linux.
MAXRSS_PER_MB = 1024 * 1024 if sys.platform == "darwin" else 1024

# On Linux a child's peak starts at its parent's size, so a command started by a pytest worker
# reports at least the worker's. A small process of its own starts it here.
MEASURE = """
import os, subprocess, sys
process = subprocess.Popen(sys.argv[1:])
_, status, usage = os.wait4(process.pid, 0)
print("peak", usage.ru_maxrss, flush=True)
os._exit(os.waitstatus_to_exitcode(status))
"""


def _run_measured(*command: str | Path) -> tuple[subprocess.CompletedProcess[str], float]:
    """Run a command from the repo root; its result and its own peak memory in MB."""
    run = subprocess.run(
        [sys.executable, "-I", "-c", MEASURE, *command],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    peak = next(line for line in run.stdout.splitlines() if line.startswith("peak "))
    return run, int(peak.split()[1]) / MAXRSS_PER_MB


def test_a_command_is_not_charged_for_the_memory_of_the_test_worker() -> None:
    ballast = bytearray(2 * LIMIT_MB * 1024 * 1024)
    _, peak_mb = _run_measured("true")
    assert len(ballast) > 0
    assert peak_mb < LIMIT_MB


def test_checking_one_file_does_not_load_the_whole_repo() -> None:
    run, peak_mb = _run_measured(BIOME, "check", "--config-path=biome.json", CHECKED)
    output = run.stdout + run.stderr

    assert run.returncode == 0, output
    assert "Checked 1 file" in output, output
    assert peak_mb < LIMIT_MB, (
        f"biome took {peak_mb:.0f} MB to check one file (limit {LIMIT_MB} MB). A rule that "
        "scans the whole repo belongs in `quality:circular` (package.json), not in biome.json."
    )


def test_the_cycle_script_fails_on_a_cycle_the_main_config_leaves_off(tmp_path: Path) -> None:
    """With the rule off, `--only` reports a cycle as a warning, which exits 0 on its own."""
    script = json.loads((ROOT / "package.json").read_text())["scripts"]["quality:circular"]
    (tmp_path / "biome.json").write_text(
        '{"linter": {"rules": {"suspicious": {"noImportCycles": "off"}}}}'
    )
    (tmp_path / "a.ts").write_text('import { b } from "./b";\nexport const a = () => b;\n')
    (tmp_path / "b.ts").write_text('import { a } from "./a";\nexport const b = () => a;\n')

    run = subprocess.run(
        [BIOME, *script.split()[1:]], cwd=tmp_path, capture_output=True, text=True, check=False
    )

    assert run.returncode != 0, run.stdout + run.stderr
    assert "noImportCycles" in run.stdout + run.stderr


def test_the_cycle_check_runs_on_a_pull_request() -> None:
    assert nx_affected.checks()["ci:circular"].runs_on("pull_request", "feature")
