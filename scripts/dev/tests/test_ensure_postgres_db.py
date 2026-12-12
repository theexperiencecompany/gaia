"""A worktree's Postgres database is created once when missing and never dropped."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

SCRIPT = Path(__file__).resolve().parents[1] / "ensure-postgres-db.sh"
URL = "postgresql://postgres:postgres@localhost:5432/gaia_wt50"  # pragma: allowlist secret
# Stands in for `docker exec postgres psql`: a database exists once a CREATE for it ran,
# and every statement it is handed is recorded.
FAKE_DOCKER = """#!/bin/bash
echo "$*" >> "$FAKE_STATE/log"
sql="${*: -1}"
if [[ "$sql" == *"FROM pg_database"* ]]; then
  name="${sql##*datname = \\'}"; name="${name%\\'}"
  [ -e "$FAKE_STATE/db-$name" ] && echo 1
elif [[ "$sql" == "CREATE DATABASE"* ]]; then
  name="${sql#*\\"}"; name="${name%\\"}"
  touch "$FAKE_STATE/db-$name"
fi
exit 0
"""


def _run(tmp_path: Path, url: str | None, *args: str) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "docker"
    fake.write_text(FAKE_DOCKER)
    fake.chmod(0o755)
    env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "FAKE_STATE": str(tmp_path)}
    if url:
        env["POSTGRES_URL"] = url
    return subprocess.run(
        ["bash", str(SCRIPT), *args], env=env, check=False, capture_output=True, text=True
    )


def _statements(tmp_path: Path) -> list[str]:
    log = tmp_path / "log"
    return log.read_text().splitlines() if log.exists() else []


def test_a_missing_database_is_created_as_the_containers_superuser(tmp_path: Path) -> None:
    assert _run(tmp_path, URL).returncode == 0
    creates = [line for line in _statements(tmp_path) if "CREATE DATABASE" in line]
    assert len(creates) == 1
    assert "-U postgres" in creates[0]
    assert 'CREATE DATABASE "gaia_wt50"' in creates[0]


def test_running_it_twice_creates_the_database_once(tmp_path: Path) -> None:
    _run(tmp_path, URL)
    assert _run(tmp_path, URL).returncode == 0
    assert sum("CREATE DATABASE" in line for line in _statements(tmp_path)) == 1


def test_it_never_drops_anything(tmp_path: Path) -> None:
    _run(tmp_path, URL)
    _run(tmp_path, URL)
    assert not any("DROP" in line for line in _statements(tmp_path))


def test_it_refuses_without_a_postgres_url(tmp_path: Path) -> None:
    assert _run(tmp_path, None).returncode != 0
    assert _statements(tmp_path) == []


def test_url_options_are_not_part_of_the_database_name(tmp_path: Path) -> None:
    url = f"{URL}?connect_timeout=10"
    assert _run(tmp_path, url).returncode == 0
    creates = [line for line in _statements(tmp_path) if "CREATE DATABASE" in line]
    assert 'CREATE DATABASE "gaia_wt50"' in creates[0]


def test_a_remote_urls_role_does_not_change_who_provisions(tmp_path: Path) -> None:
    url = "postgresql://u:p@db.internal:6543/gaia_wt50"  # pragma: allowlist secret
    assert _run(tmp_path, url).returncode == 0
    assert all("-U postgres" in line for line in _statements(tmp_path))


def test_name_prints_the_database_and_touches_nothing(tmp_path: Path) -> None:
    result = _run(tmp_path, f"{URL}?sslmode=disable", "--name")
    assert result.stdout.strip() == "gaia_wt50"
    assert _statements(tmp_path) == []
