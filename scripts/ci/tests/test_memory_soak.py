"""Tests for scripts/ci/memory_soak.py: cgroup parsing, budget scoring, and CLI reporting."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

CI_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CI_DIR))

from lib.memory_budgets import MEMORY_BUDGETS
import memory_soak


def _write_cgroup(root: Path, reading: memory_soak.ContainerReading) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    mib = 1024 * 1024
    (root / "memory.current").write_text(f"{int(reading.rss_mb * mib)}\n")
    (root / "memory.swap.current").write_text(f"{int(reading.swap_mb * mib)}\n")
    (root / "memory.stat").write_text(
        f"anon {int(reading.anon_mb * mib)}\n"
        f"zswap {int(reading.zswap_mb * mib)}\n"
        f"zswapped {int(reading.zswapped_mb * mib)}\n"
        f"pgmajfault {reading.pgmajfault}\n"
    )
    return root


def test_read_cgroup_dir_computes_true_footprint_and_disk_swap_spill(tmp_path: Path) -> None:
    cg = _write_cgroup(
        tmp_path / "api",
        memory_soak.ContainerReading(
            service="api",
            rss_mb=210.0,
            swap_mb=320.0,
            anon_mb=180.0,
            zswap_mb=55.0,
            zswapped_mb=220.0,
            pgmajfault=42,
        ),
    )

    reading = memory_soak.read_cgroup_dir("api", cg)

    assert reading.rss_mb == 210.0
    assert reading.swap_mb == 320.0
    assert reading.total_mb == 530.0
    assert reading.disk_swap_mb == 100.0
    assert reading.zswap_mb == 55.0
    assert reading.pgmajfault == 42


def test_evaluate_readings_flags_rss_and_total_footprint_regressions() -> None:
    ok_voice = memory_soak.ContainerReading(
        service="voice",
        rss_mb=98.0,
        swap_mb=0.0,
        anon_mb=92.0,
        zswap_mb=0.0,
        zswapped_mb=0.0,
        pgmajfault=0,
    )
    bloated_api = memory_soak.ContainerReading(
        service="api",
        rss_mb=240.0,
        swap_mb=400.0,
        anon_mb=210.0,
        zswap_mb=80.0,
        zswapped_mb=300.0,
        pgmajfault=900,
    )

    violations = memory_soak.evaluate_readings([ok_voice, bloated_api], MEMORY_BUDGETS)

    assert len(violations) == 1
    assert violations[0].budget_key == "api:soak_total_mb"
    assert violations[0].measured_mb == 640.0


def test_cli_exits_zero_when_under_budget_and_writes_step_summary(tmp_path: Path) -> None:
    api_cg = _write_cgroup(
        tmp_path / "api",
        memory_soak.ContainerReading("api", 200.0, 150.0, 180.0, 40.0, 150.0, 0),
    )
    voice_cg = _write_cgroup(
        tmp_path / "voice",
        memory_soak.ContainerReading("voice", 95.0, 0.0, 90.0, 0.0, 0.0, 0),
    )
    summary_file = tmp_path / "summary.md"

    result = subprocess.run(
        [
            sys.executable,
            str(CI_DIR / "memory_soak.py"),
            "--service",
            f"api:{api_cg}",
            "--service",
            f"voice:{voice_cg}",
            "--summary-out",
            str(summary_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    written = summary_file.read_text()
    assert "| `api` | 200.0 |" in written
    assert "| `voice` | 95.0 |" in written
    assert "PASS" in written
    assert "FAIL" not in written


def test_cli_exits_nonzero_when_snapshot_exceeds_budget(tmp_path: Path) -> None:
    snap = tmp_path / "snap.json"
    snap.write_text(json.dumps([{"service": "voice", "rss_mb": 145.0, "swap_mb": 0.0}]))

    result = subprocess.run(
        [sys.executable, str(CI_DIR / "memory_soak.py"), "--snapshot", str(snap)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert "voice:soak_rss_mb" in result.stdout
    assert "FAIL" in result.stdout


def test_readings_from_json_rejects_non_list() -> None:
    with pytest.raises(ValueError, match="list"):
        memory_soak.readings_from_json('{"service": "api"}')
