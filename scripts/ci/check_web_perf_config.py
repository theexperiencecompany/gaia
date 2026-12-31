#!/usr/bin/env python3
"""check_web_perf_config.py — static guardrails for local next dev RAM, config, and budget wiring.

Prevents silent regressions that do not fail unit tests or builds:
- apps/web/package.json dev script raising --max-old-space-size above the ratcheted ceiling
- apps/web/next.config.mjs enabling dev turbopackSourceMaps unconditionally or re-enabling
  turbopackSeedCacheFromWorktree (which triggers multi-GB cross-worktree cache compaction)
- libs/shared/ts root or chat barrel re-exporting TOOL_FIXTURES / getFixture
- verify-page-bundles.mjs or perf-invariants.mjs detaching from scripts/ci/lib/web_perf_budgets.py
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

from lib.web_perf_budgets import WEB_DEV_BUDGETS

REPO_ROOT = Path(__file__).resolve().parents[2]
MAX_OLD_SPACE_RE = re.compile(r"--max-old-space-size=(\d+)")
TURBOPACK_SOURCE_MAPS_RE = re.compile(r"\bturbopackSourceMaps\s*:\s*([^,\n]+)")
SEED_WORKTREE_RE = re.compile(r"\bturbopackSeedCacheFromWorktree\s*:\s*true\b")
FIXTURE_REEXPORT_RE = re.compile(r"\b(?:TOOL_FIXTURES|getFixture)\b")


def check_repo(root: Path = REPO_ROOT) -> list[str]:
    """Return every web performance configuration violation found under root."""
    errors: list[str] = []

    pkg_path = root / "apps" / "web" / "package.json"
    pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
    dev_script = str(pkg.get("scripts", {}).get("dev", ""))
    limit_mb = WEB_DEV_BUDGETS["dev_node_max_old_space_mb"]
    match = MAX_OLD_SPACE_RE.search(dev_script)
    if not match:
        errors.append(
            f"apps/web/package.json: scripts.dev must cap Node heap with "
            f"--max-old-space-size=<={limit_mb}"
        )
    elif int(match.group(1)) > limit_mb:
        errors.append(
            f"apps/web/package.json: scripts.dev sets --max-old-space-size={match.group(1)}, "
            f"exceeding WEB_DEV_BUDGETS['dev_node_max_old_space_mb'] ({limit_mb})"
        )

    next_cfg_path = root / "apps" / "web" / "next.config.mjs"
    next_cfg = next_cfg_path.read_text(encoding="utf-8")
    sm_match = TURBOPACK_SOURCE_MAPS_RE.search(next_cfg)
    if not sm_match:
        errors.append(
            "apps/web/next.config.mjs: missing turbopackSourceMaps opt-in guard "
            '(expected `turbopackSourceMaps: process.env.DEV_SOURCE_MAPS === "true"`)'
        )
    else:
        sm_val = sm_match.group(1).strip()
        if sm_val == "true" or "DEV_SOURCE_MAPS" not in sm_val:
            errors.append(
                f"apps/web/next.config.mjs: turbopackSourceMaps ({sm_val}) must stay gated behind "
                "DEV_SOURCE_MAPS so local dev stays off source-map RAM/disk bloat by default"
            )
    if SEED_WORKTREE_RE.search(next_cfg):
        errors.append(
            "apps/web/next.config.mjs: turbopackSeedCacheFromWorktree: true causes multi-GB "
            "cross-worktree cache compaction spikes; keep it disabled"
        )

    for rel in ("libs/shared/ts/src/index.ts", "libs/shared/ts/src/chat/index.ts"):
        barrel = (root / rel).read_text(encoding="utf-8")
        if FIXTURE_REEXPORT_RE.search(barrel):
            errors.append(
                f"{rel}: must not re-export TOOL_FIXTURES or getFixture "
                "(import from @gaia/shared/chat/fixtures subpath instead)"
            )

    for rel in (
        "apps/web/scripts/verify-page-bundles.mjs",
        "tools/web-review/perf-invariants.mjs",
    ):
        text = (root / rel).read_text(encoding="utf-8")
        if "load-web-perf-budgets.mjs" not in text:
            errors.append(
                f"{rel}: must load its budgets via scripts/ci/load-web-perf-budgets.mjs "
                "so baseline-growth ratchets every threshold"
            )

    return errors


def main() -> int:
    errors = check_repo()
    if errors:
        for err in errors:
            print(f"::error::{err}")
        print(f"web-perf-config: {len(errors)} violation(s)")
        return 1
    print("web-perf-config: all dev RAM, config, and budget-wiring invariants hold")
    return 0


if __name__ == "__main__":
    sys.exit(main())
