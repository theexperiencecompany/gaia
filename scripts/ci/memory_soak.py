#!/usr/bin/env python3
"""memory_soak.py — score container cgroup v2 memory readings against MEMORY_BUDGETS.

Reads live cgroup v2 files (or JSON snapshots captured during a built-image soak),
compares each service's RSS (`memory.current`) and true total footprint
(`memory.current + memory.swap.current`) against `scripts/ci/lib/memory_budgets.py`,
emits a Markdown summary table (writing to GITHUB_STEP_SUMMARY when present), and
exits non-zero if any ceiling is exceeded.

Usage::

    python3 scripts/ci/memory_soak.py --service api:/sys/fs/cgroup/api --service voice:/sys/fs/cgroup/voice
    python3 scripts/ci/memory_soak.py --snapshot soak-readings.json
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys

from lib.memory_budgets import MEMORY_BUDGETS

BYTES_PER_MIB = 1024 * 1024


@dataclass(frozen=True)
class ContainerReading:
    """Point-in-time cgroup v2 memory reading for one service."""

    service: str
    rss_mb: float
    swap_mb: float
    anon_mb: float
    zswap_mb: float
    zswapped_mb: float
    pgmajfault: int

    @property
    def total_mb(self) -> float:
        """True footprint across RAM and swap (zswap + disk)."""
        return round(self.rss_mb + self.swap_mb, 1)

    @property
    def disk_swap_mb(self) -> float:
        """Swap bytes that spilled past zswap onto disk."""
        return round(max(0.0, self.swap_mb - self.zswapped_mb), 1)


@dataclass(frozen=True)
class BudgetViolation:
    """One service reading that crossed its ratcheted ceiling."""

    service: str
    budget_key: str
    measured_mb: float
    ceiling_mb: float


def parse_memory_stat(text: str) -> dict[str, int]:
    """Parse Linux cgroup v2 `memory.stat` key/value lines into ints."""
    stats: dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            stats[parts[0]] = int(parts[1])
    return stats


def read_cgroup_dir(service: str, cgroup_dir: Path) -> ContainerReading:
    """Read cgroup v2 memory files for a running container."""
    current = int((cgroup_dir / "memory.current").read_text().strip())
    swap_path = cgroup_dir / "memory.swap.current"
    swap = int(swap_path.read_text().strip()) if swap_path.is_file() else 0
    stat_path = cgroup_dir / "memory.stat"
    stats = parse_memory_stat(stat_path.read_text()) if stat_path.is_file() else {}
    return ContainerReading(
        service=service,
        rss_mb=round(current / BYTES_PER_MIB, 1),
        swap_mb=round(swap / BYTES_PER_MIB, 1),
        anon_mb=round(stats.get("anon", 0) / BYTES_PER_MIB, 1),
        zswap_mb=round(stats.get("zswap", 0) / BYTES_PER_MIB, 1),
        zswapped_mb=round(stats.get("zswapped", 0) / BYTES_PER_MIB, 1),
        pgmajfault=stats.get("pgmajfault", 0),
    )


def readings_from_json(raw: str) -> list[ContainerReading]:
    """Load container readings from a JSON list of dicts."""
    items = json.loads(raw)
    if not isinstance(items, list):
        raise ValueError("snapshot JSON must be a list of service readings")
    return [
        ContainerReading(
            service=str(item["service"]),
            rss_mb=round(float(item["rss_mb"]), 1),
            swap_mb=round(float(item.get("swap_mb", 0.0)), 1),
            anon_mb=round(float(item.get("anon_mb", 0.0)), 1),
            zswap_mb=round(float(item.get("zswap_mb", 0.0)), 1),
            zswapped_mb=round(float(item.get("zswapped_mb", 0.0)), 1),
            pgmajfault=int(item.get("pgmajfault", 0)),
        )
        for item in items
    ]


def evaluate_readings(
    readings: Sequence[ContainerReading],
    budgets: Mapping[str, int | float] = MEMORY_BUDGETS,
) -> list[BudgetViolation]:
    """Return every reading that exceeds its `<service>:soak_rss_mb` or `soak_total_mb` budget."""
    violations: list[BudgetViolation] = []
    for reading in readings:
        rss_key = f"{reading.service}:soak_rss_mb"
        total_key = f"{reading.service}:soak_total_mb"
        if rss_key in budgets and reading.rss_mb > float(budgets[rss_key]):
            violations.append(
                BudgetViolation(reading.service, rss_key, reading.rss_mb, float(budgets[rss_key]))
            )
        if total_key in budgets and reading.total_mb > float(budgets[total_key]):
            violations.append(
                BudgetViolation(
                    reading.service, total_key, reading.total_mb, float(budgets[total_key])
                )
            )
    return violations


def format_summary_markdown(
    readings: Sequence[ContainerReading],
    violations: Sequence[BudgetViolation],
    budgets: Mapping[str, int | float] = MEMORY_BUDGETS,
) -> str:
    """Render a concise Markdown table for stdout and GITHUB_STEP_SUMMARY."""
    violated_keys = {v.budget_key for v in violations}
    lines = [
        "### Memory Soak Scorecard",
        "",
        "| Service | RSS (MB) | RSS Budget | Total (RSS+Swap) | Total Budget | zswap (MB) | Disk Swap (MB) | pgmajfault | Status |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for r in readings:
        rss_key = f"{r.service}:soak_rss_mb"
        total_key = f"{r.service}:soak_total_mb"
        rss_limit = f"{budgets[rss_key]}" if rss_key in budgets else "-"
        total_limit = f"{budgets[total_key]}" if total_key in budgets else "-"
        failed = rss_key in violated_keys or total_key in violated_keys
        status = "FAIL" if failed else "PASS"
        lines.append(
            f"| `{r.service}` | {r.rss_mb:.1f} | {rss_limit} | {r.total_mb:.1f} | "
            f"{total_limit} | {r.zswap_mb:.1f} | {r.disk_swap_mb:.1f} | {r.pgmajfault} | {status} |"
        )
    if violations:
        lines.append("")
        lines.append("Violations:")
        for v in violations:
            lines.append(
                f"- `{v.budget_key}`: measured `{v.measured_mb:.1f} MB` > budget `{v.ceiling_mb:.1f} MB`"
            )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--service",
        action="append",
        default=[],
        help="Service and cgroup v2 directory as `<service>:<path>` (repeatable).",
    )
    parser.add_argument(
        "--snapshot",
        type=Path,
        default=None,
        help="Path to a JSON file containing container readings.",
    )
    parser.add_argument(
        "--summary-out",
        type=Path,
        default=None,
        help="Optional Markdown file to append the scorecard to (defaults to GITHUB_STEP_SUMMARY).",
    )
    args = parser.parse_args(argv)

    readings: list[ContainerReading] = []
    if args.snapshot is not None:
        readings.extend(readings_from_json(args.snapshot.read_text()))
    for spec in args.service:
        if ":" not in spec:
            parser.error(f"--service must be `<service>:<cgroup_dir>`, got {spec!r}")
        service, raw_path = spec.split(":", 1)
        readings.append(read_cgroup_dir(service, Path(raw_path)))

    if not readings:
        parser.error("pass at least one --service or --snapshot")

    violations = evaluate_readings(readings)
    summary = format_summary_markdown(readings, violations)
    sys.stdout.write(summary)

    summary_target = args.summary_out
    if summary_target is None and (env_summary := os.environ.get("GITHUB_STEP_SUMMARY")):
        summary_target = Path(env_summary)
    if summary_target is not None:
        with summary_target.open("a") as handle:
            handle.write(summary)

    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
