"""`sim-stack.sh up` publishes the endpoints the harnesses read, and fails when a process dies booting."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "ci" / "sim-stack.sh"
POSTGRES_URL = "postgresql://gaia:gaia@localhost:5732/gaia_test"


def _stub(bin_dir: Path, name: str, body: str) -> None:
    path = bin_dir / name
    path.write_text(f"#!/usr/bin/env bash\n{body}\n")
    path.chmod(0o755)


def _up(
    tmp_path: Path, *, process: str, curl: str = "exit 0", postgres_url: str | None = POSTGRES_URL
) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _stub(bin_dir, "curl", curl)
    # uv and pnpm start the stack's processes; each runs `process`.
    _stub(bin_dir, "uv", process)
    _stub(bin_dir, "pnpm", process)
    env = {k: v for k, v in os.environ.items() if k != "POSTGRES_URL"}
    env |= {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "OUT_DIR": str(tmp_path / "logs"),
        "GITHUB_ENV": str(tmp_path / "github_env"),
        "BOOT_TIMEOUT_SECONDS": "5",
    }
    if postgres_url is not None:
        env["POSTGRES_URL"] = postgres_url
    return subprocess.run(
        ["bash", str(SCRIPT), "up"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_up_publishes_the_endpoints_the_harnesses_read(tmp_path: Path) -> None:
    result = _up(tmp_path, process="exec sleep 2")
    assert result.returncode == 0, result.stderr
    published = set((tmp_path / "github_env").read_text().splitlines())
    assert {"WEB_PORT=3000", "API_PORT=18400", "GAIA_API_URL=http://localhost:18400"} <= published


def test_up_refuses_a_lane_whose_services_were_never_prepared(tmp_path: Path) -> None:
    result = _up(tmp_path, process="exec sleep 2", postgres_url=None)
    assert result.returncode != 0
    assert "POSTGRES_URL is required (test-services.sh prepare)" in result.stderr
    assert not (tmp_path / "github_env").exists()


def test_up_fails_when_a_process_exits_while_starting(tmp_path: Path) -> None:
    result = _up(tmp_path, process="exit 1", curl="exit 7")
    assert result.returncode != 0
    assert "llm-stub exited while starting" in result.stdout + result.stderr
    assert not (tmp_path / "github_env").exists()


@pytest.mark.parametrize(
    ("used", "percent", "full"), [("6000", "98%", True), ("2100", "35%", False)]
)
def test_space_names_a_full_build_folder(
    tmp_path: Path, used: str, percent: str, full: bool
) -> None:
    """Regression for #2987: a full folder made the web server answer 500, and only the specs said so."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    row = f"tmpfs 6144 {used} 44 {percent} /x"
    _stub(bin_dir, "df", f"echo Filesystem; echo '{row}'")
    result = subprocess.run(
        ["bash", str(SCRIPT), "space", str(tmp_path)],
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert ("::error::" in result.stdout) is full
    assert f"{used} of 6144 MB" in result.stdout


def test_the_dev_servers_build_output_has_room_for_a_whole_run() -> None:
    """Regression for #2987: 2 GB filled up part-way through the suite."""
    workflows = REPO_ROOT / ".github" / "workflows"
    text = "".join((workflows / name).read_text() for name in ("ci.yml", "e2e-agentic.yml"))
    sizes = re.findall(r"mount -t tmpfs -o \"?size=(\d+)[gG]\S*.* \S*apps/web/\.next", text)
    assert len(sizes) == 3
    assert min(map(int, sizes)) >= 4
