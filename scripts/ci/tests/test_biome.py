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
WHOLE_REPO_LIMIT_MB = 900
RULES = ROOT / "config" / "biome-rules"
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


def test_checking_one_file_does_not_load_the_whole_repo() -> None:
    run, peak_mb = peak_of([str(BIOME), "check", "--config-path=biome.json", CHECKED])

    assert run.returncode == 0, run.stdout
    assert "Checked 1 file" in run.stdout, run.stdout
    assert peak_mb < LIMIT_MB, (
        f"biome took {peak_mb:.0f} MB to check one file (limit {LIMIT_MB} MB). A rule that "
        "scans the whole repo belongs in `quality:circular` (package.json), not in biome.json."
    )


def test_the_whole_repo_scan_skips_the_generated_api_types() -> None:
    """Regression: a file excluded with one `!` is still loaded, and schema.d.ts alone took 1 GB."""
    script = json.loads((ROOT / "package.json").read_text())["scripts"]["quality:circular"]

    run, peak_mb = peak_of([str(BIOME), *script.split()[1:]])

    assert run.returncode == 0, run.stdout
    assert peak_mb < WHOLE_REPO_LIMIT_MB, (
        f"biome took {peak_mb:.0f} MB to scan the repo (limit {WHOLE_REPO_LIMIT_MB} MB). "
        "Exclude a large generated file in biome.json with `!!`, which never loads it."
    )


def test_no_custom_rule_uses_a_unicode_word_class() -> None:
    """Regression: `\\w` in these rules took linting the web app from 152 s of CPU to 388 s."""
    slow = [rule.name for rule in RULES.glob("*.grit") if r"\w" in rule.read_text()]

    assert list(RULES.glob("*.grit"))
    assert slow == [], f"write [A-Za-z0-9_] for \\w in: {slow}"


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
