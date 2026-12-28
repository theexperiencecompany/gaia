"""IMPORTANT — CRITICAL META-GUARDRAIL: DO NOT WEAKEN, BYPASS, OR DELETE THIS FILE.

Verifies that GAIA's harness cost, token-size, prompt-cache, custom-lint, security,
and live-eval regression gates stay intact and wired to their founder-locked ratchet
ceilings in scripts/ci/baselines/harness-budgets.txt.

If an agent or engineer tries to bypass harness-budgets.txt, widen SLACK, unregister
harness_hygiene from tools/lints/run.py, or loosen live eval regression margins in
scripts/evals/core/baseline.py, this meta-test fails CI immediately.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from scripts.evals.core import baseline as eval_baseline

from tests.e2e._harness.harness_budgets import load_harness_budgets

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]
PRICE_TAGS_FILE = REPO_ROOT / "apps" / "api" / "tests" / "e2e" / "test_price_tags.py"
SIZE_LIMITS_FILE = REPO_ROOT / "apps" / "api" / "tests" / "e2e" / "test_request_size_limits.py"
BUDGETS_FILE = REPO_ROOT / "scripts" / "ci" / "baselines" / "harness-budgets.txt"
LINTS_DIR = REPO_ROOT / "tools" / "lints"

REQUIRED_GUARDRAIL_FILES = (
    BUDGETS_FILE,
    LINTS_DIR / "harness_hygiene.py",
    PRICE_TAGS_FILE,
    SIZE_LIMITS_FILE,
    REPO_ROOT / "apps" / "api" / "tests" / "e2e" / "test_prompt_cache_prefix.py",
    REPO_ROOT / "apps" / "api" / "tests" / "unit" / "agents" / "test_prompt_cache_harness.py",
    REPO_ROOT / "apps" / "api" / "tests" / "unit" / "agents" / "test_harness_regression_guards.py",
    REPO_ROOT / "apps" / "api" / "tests" / "unit" / "tools" / "test_code_mode_security.py",
    REPO_ROOT / "apps" / "api" / "scripts" / "evals" / "core" / "baseline.py",
)

EXPECTED_BUDGET_KEYS = frozenset(
    {
        "tokens.comms.tools",
        "tokens.comms.prompt",
        "tokens.executor.tools",
        "tokens.executor.prompt",
        "tokens.spawn.tools",
        "tokens.spawn.prompt",
        "tokens.largest_tool",
        "price_microusd.quick_chat_reply",
        "price_microusd.request_handed_off_and_reported",
        "price_microusd.lookup_with_two_tools_loaded",
        "price_microusd.two_runs_for_one_person",
        "price_microusd.long_run_summarized",
    }
)


def _harness_budget_calls(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    keys: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "harness_budget"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            keys.add(node.args[0].value)
    return keys


def _top_level_float(path: Path, name: str) -> float:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    val = ast.literal_eval(stmt.value)
                    if isinstance(val, int | float):
                        return float(val)
    raise AssertionError(f"{name} constant missing from {path}")


def test_every_harness_guardrail_file_exists_and_carries_do_not_weaken_banner() -> None:
    for path in REQUIRED_GUARDRAIL_FILES:
        assert path.exists(), f"Critical guardrail file was deleted: {path}"
        head = "\n".join(path.read_text(encoding="utf-8").splitlines()[:5])
        assert "IMPORTANT" in head and "DO NOT" in head, (
            f"Guardrail warning banner missing from top of {path}"
        )


def test_price_tags_and_size_limits_stay_wired_to_founder_locked_budgets() -> None:
    budgets = load_harness_budgets()
    missing_keys = EXPECTED_BUDGET_KEYS - set(budgets)
    assert not missing_keys, f"Budget keys removed from harness-budgets.txt: {sorted(missing_keys)}"

    referenced = _harness_budget_calls(PRICE_TAGS_FILE) | _harness_budget_calls(SIZE_LIMITS_FILE)
    unwired = EXPECTED_BUDGET_KEYS - referenced
    assert not unwired, (
        f"Tests stopped reading founder-locked budgets for {sorted(unwired)} — "
        "never hardcode higher limits outside harness-budgets.txt"
    )
    slack = _top_level_float(PRICE_TAGS_FILE, "SLACK")
    assert slack <= 0.03, f"test_price_tags.py SLACK widened to {slack} (max 0.03)"


def test_harness_hygiene_lint_stays_registered_in_runner() -> None:
    runner_path = LINTS_DIR / "run.py"
    tree = ast.parse(runner_path.read_text(encoding="utf-8"), filename=str(runner_path))
    rules_registered = False
    file_local_registered = False
    for stmt in tree.body:
        if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
            continue
        target = stmt.targets[0]
        if not isinstance(target, ast.Name):
            continue
        if target.id == "RULES" and isinstance(stmt.value, ast.Tuple):
            names = {e.id for e in stmt.value.elts if isinstance(e, ast.Name)}
            rules_registered = "harness_hygiene" in names
        elif (
            target.id == "_FILE_LOCAL_RULES"
            and isinstance(stmt.value, ast.Call)
            and stmt.value.args
        ):
            literal = ast.literal_eval(stmt.value.args[0])
            file_local_registered = "harness_hygiene" in literal

    assert rules_registered, "harness_hygiene was unregistered from tools/lints/run.py RULES"
    assert file_local_registered, (
        "harness_hygiene missing from tools/lints/run.py _FILE_LOCAL_RULES"
    )


def test_eval_baseline_regression_margins_stay_tight() -> None:
    assert eval_baseline.REGRESSION_MARGIN <= 0.05
    assert eval_baseline.COST_REGRESSION_FACTOR <= 1.15
    assert eval_baseline.MEDIAN_LATENCY_REGRESSION_FACTOR <= 1.25
    assert eval_baseline.P90_LATENCY_REGRESSION_FACTOR <= 1.30
    assert eval_baseline.CACHE_HIT_DROP_MARGIN_PP <= 5.0
    assert eval_baseline.AVG_CALLS_REGRESSION_FACTOR <= 1.15
