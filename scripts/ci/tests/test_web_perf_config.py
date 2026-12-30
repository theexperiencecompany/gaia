"""check_web_perf_config.py: local dev RAM, next.config, barrel, and budget-wiring guardrails."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

import check_web_perf_config
from lib import web_perf_budgets


def _seed_valid_repo(root: Path) -> None:
    files = {
        "apps/web/package.json": json.dumps(
            {"scripts": {"dev": "NODE_OPTIONS='--max-old-space-size=1024' next dev --turbopack"}}
        ),
        "apps/web/next.config.mjs": (
            'const config = { experimental: { turbopackSourceMaps: process.env.DEV_SOURCE_MAPS === "true" } };\n'
        ),
        "libs/shared/ts/src/index.ts": 'export { foo } from "./chat";\n',
        "libs/shared/ts/src/chat/index.ts": 'export type { ToolFixture } from "./fixtures";\n',
        "apps/web/scripts/verify-page-bundles.mjs": 'import { loadWebPerfBudgets } from "../../../scripts/ci/load-web-perf-budgets.mjs";\n',
        "tools/web-review/perf-invariants.mjs": 'import { loadWebPerfBudgets } from "../../scripts/ci/load-web-perf-budgets.mjs";\n',
    }
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def test_real_repo_passes() -> None:
    assert check_web_perf_config.check_repo() == []


def test_node_budget_loader_matches_python_source_of_truth() -> None:
    loader = check_web_perf_config.REPO_ROOT / "scripts/ci/load-web-perf-budgets.mjs"
    result = subprocess.run(
        ["node", str(loader)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(result.stdout) == json.loads(web_perf_budgets.dump_json())


def test_detects_raised_dev_heap_cap(tmp_path: Path) -> None:
    _seed_valid_repo(tmp_path)
    (tmp_path / "apps/web/package.json").write_text(
        json.dumps({"scripts": {"dev": "NODE_OPTIONS='--max-old-space-size=4096' next dev"}}),
        encoding="utf-8",
    )
    errors = check_web_perf_config.check_repo(tmp_path)
    assert any("--max-old-space-size=4096" in e for e in errors)


def test_detects_unconditional_dev_source_maps_and_worktree_seed(tmp_path: Path) -> None:
    _seed_valid_repo(tmp_path)
    (tmp_path / "apps/web/next.config.mjs").write_text(
        "const config = { experimental: { turbopackSourceMaps: true, turbopackSeedCacheFromWorktree: true } };\n",
        encoding="utf-8",
    )
    errors = check_web_perf_config.check_repo(tmp_path)
    assert any("turbopackSourceMaps" in e for e in errors)
    assert any("turbopackSeedCacheFromWorktree" in e for e in errors)


def test_detects_fixture_barrel_reexport(tmp_path: Path) -> None:
    _seed_valid_repo(tmp_path)
    (tmp_path / "libs/shared/ts/src/index.ts").write_text(
        'export { TOOL_FIXTURES } from "./chat";\n',
        encoding="utf-8",
    )
    errors = check_web_perf_config.check_repo(tmp_path)
    assert any("TOOL_FIXTURES" in e for e in errors)


def test_detects_detached_budget_scripts(tmp_path: Path) -> None:
    _seed_valid_repo(tmp_path)
    (tmp_path / "apps/web/scripts/verify-page-bundles.mjs").write_text(
        "const PAGES = [];\n",
        encoding="utf-8",
    )
    errors = check_web_perf_config.check_repo(tmp_path)
    assert any("verify-page-bundles.mjs" in e for e in errors)
