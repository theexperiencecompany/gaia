"""Biome stays small on one file, and the import-cycle scan it no longer does there still fails a PR."""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys

from lib import nx_affected
import pytest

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


def test_every_regex_in_a_rule_waits_for_a_plain_text_test() -> None:
    """Regression: Biome compiles a regex again for every string it meets; linting the web app took 200 s of CPU."""
    unguarded = [
        f"{rule.name}: {clause[:60]}"
        for rule in RULES.glob("*.grit")
        for clause in re.split(r"where \{\s*", rule.read_text())[1:]
        if '<: r"' in clause and "<: includes " not in clause.split('<: r"')[0]
    ]
    assert unguarded == [], 'put `$value <: includes "..."` before the regex'


def test_an_import_rule_reads_only_the_imports_that_name_its_package() -> None:
    """Its snippets are tried on every node of a file, up to 25 of them, unless JsImport() stands first."""
    unguarded = [
        rule.name
        for rule in RULES.glob("*.grit")
        if re.search(r"^\s+`import ", rule.read_text(), re.MULTILINE)
        and not re.search(
            r"JsImport\(\) as \$node where \{\s*\$node <: includes ", rule.read_text()
        )
    ]
    assert unguarded == []


@pytest.mark.parametrize(
    ("rule", "violation"),
    [
        ("no-apple-symbols", '<Image systemName="star" />'),
        ("no-barrel-reexport", 'export * from "./x"'),
        ("no-built-class", "const c = `bg-${tone}`"),
        ("no-chevron-from-icons", 'import { Star, ChevronDown } from "@icons"'),
        ("no-color-value", 'const c = "solid #abc"'),
        ("no-color-value", '<i color="rgba(0,0,0,1)" />'),
        ("no-color-value", 'const c = "white"'),
        ("no-direct-clipboard", 'navigator.clipboard.writeText("x")'),
        ("no-direct-gaia-icons-import", 'import { Star } from "@theexperiencecompany/gaia-icons"'),
        ("no-faded-ink", '<i className="p-1 text-ink-muted/50" />'),
        ("no-faded-surface", 'const c = "bg-card/50"'),
        ("no-forced-dark", 'const c = "dark bg-card"'),
        ("no-handmade-card", 'const c = "bg-card rounded-xl p-4"'),
        ("no-hugeicons-import", 'import { Star } from "@hugeicons/react"'),
        ("no-ink-surface", "const c = `bg-ink ${x}`"),
        ("no-loose-layer", 'const c = "z-60"'),
        ("no-motion-full-import", 'import { useInView, motion } from "motion/react"'),
        ("no-motion-react-heavy-imports", 'import { m as x } from "motion/react"'),
        ("no-shade-class", 'const c = "hover:bg-zinc-800"'),
        ("no-shade-class", 'const c = "bg-(--color-red-500)"'),
        ("no-shadow", 'const c = "drop-shadow-md"'),
        ("no-shadow", 'const s = { boxShadow: "none" }'),
        ("no-theme-fork", 'const c = "light:hover:bg-card"'),
    ],
)
def test_each_rule_reports_its_violation(tmp_path: Path, rule: str, violation: str) -> None:
    (tmp_path / "biome.json").write_text(
        json.dumps(
            {
                "root": True,
                "linter": {"rules": {"recommended": False}},
                "plugins": [str(RULES / f"{rule}.grit")],
            }
        )
    )
    (tmp_path / "x.tsx").write_text(f"{violation};\n")

    run = subprocess.run(
        [BIOME, "lint", "x.tsx"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert "Found 1 error" in run.stderr + run.stdout, run.stdout + run.stderr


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
