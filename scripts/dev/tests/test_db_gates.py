"""`mise db:lint` fails when alembic cannot generate the SQL, instead of linting empty input."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "dev" / "db-gates.sh"
MIGRATION_SQL = "CREATE TABLE t (id text PRIMARY KEY);"


def run_lint(bin_dir: Path, uv_body: str) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Run the lint gate with a fake uv (alembic) and a squawk that records what it linted."""
    squawk_log = bin_dir / "squawk.log"
    (bin_dir / "uv").write_text(f"#!/bin/sh\n{uv_body}\n")
    # The linted file is squawk's last argument, after --config.
    (bin_dir / "squawk").write_text(f'#!/bin/sh\nfor a; do :; done\ncat "$a" > {squawk_log}\n')
    for tool in ("uv", "squawk"):
        (bin_dir / tool).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    result = subprocess.run(
        ["bash", str(SCRIPT), "lint"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, squawk_log


def test_a_failed_generation_fails_the_gate_without_linting(tmp_path: Path) -> None:
    result, squawk_log = run_lint(tmp_path, "echo 'settings missing' >&2; exit 1")
    assert result.returncode != 0
    assert "could not generate the migration SQL" in result.stderr
    assert not squawk_log.exists()


def test_empty_sql_fails_the_gate(tmp_path: Path) -> None:
    result, squawk_log = run_lint(tmp_path, "exit 0")
    assert result.returncode != 0
    assert "generated no SQL" in result.stderr
    assert not squawk_log.exists()


def test_generated_sql_reaches_squawk(tmp_path: Path) -> None:
    result, squawk_log = run_lint(tmp_path, f"echo '{MIGRATION_SQL}'")
    assert result.returncode == 0, result.stderr
    assert squawk_log.read_text().strip() == MIGRATION_SQL
