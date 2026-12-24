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
# Linux counts the starting process's own peak as its child's, so a small one starts biome:
# from a 400 MB pytest, /bin/true read 411 MB.
MEASURE = """
import os, subprocess, sys
process = subprocess.Popen(sys.argv[1:], stderr=subprocess.STDOUT)
_, status, usage = os.wait4(process.pid, 0)
process.returncode = os.waitstatus_to_exitcode(status)
print(f"\\npeak {usage.ru_maxrss}")
sys.exit(process.returncode)
"""


def peak_of(command: list[str]) -> tuple[subprocess.CompletedProcess[str], float]:
    """Run a command and return it with its peak memory in MB."""
    run = subprocess.run(
        [sys.executable, "-I", "-c", MEASURE, *command],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return run, int(run.stdout.rsplit("peak ", 1)[1]) / MAXRSS_PER_MB


def test_the_peak_is_the_commands_own_and_not_pytests() -> None:
    ballast = b"x" * (LIMIT_MB * 1024 * 1024)
    _, peak_mb = peak_of(["true"])
    assert len(ballast) and peak_mb < LIMIT_MB / 2


#: Runs a command and prints its peak memory. Linux counts what the parent held when it started a
#: program as that program's own, so the parent has to be this small process and not pytest.
PEAK_OF = """
import resource, subprocess, sys
code = subprocess.run(sys.argv[1:]).returncode
print("peak", resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
sys.exit(code)
"""


def _peak_mb(*command: str | Path) -> tuple[float, str]:
    """Run command from the repo root; return its peak memory and what it printed."""
    process = subprocess.run(
        [sys.executable, "-c", PEAK_OF, *command],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    assert process.returncode == 0, process.stdout
    output, _, peak = process.stdout.rpartition("peak ")
    return int(peak) / MAXRSS_PER_MB, output


def test_the_test_runners_own_memory_is_not_counted() -> None:
    """Regression: the check read 440 MB for biome on a runner whose pytest held that much."""
    held = bytearray(LIMIT_MB * 2 * 1024 * 1024)
    held[::4096] = b"x" * len(held[::4096])

    peak_mb, _ = _peak_mb(sys.executable, "-c", "")

    assert peak_mb < LIMIT_MB


def test_checking_one_file_does_not_load_the_whole_repo() -> None:
    peak_mb, output = _peak_mb(BIOME, "check", "--config-path=biome.json", CHECKED)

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
