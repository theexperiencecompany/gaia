"""memory_budgets.py — ratcheted memory ceilings for GAIA's backend and voice worker.

Single source of truth read by boot-budget tests, steady-state leak-slope tests, and
built-image soak checks. Ratcheted by scripts/ci/baselines.py (baseline-growth): adding
a new key tightens monitoring, while raising or removing any ceiling requires founder approval.
"""

from __future__ import annotations

from collections.abc import Mapping

# Ceilings measured on Python 3.15 Linux (x86_64/arm64). Tighten as memory drops further;
# never raise without founder approval in the diff.
MEMORY_BUDGETS: Mapping[str, int | float] = {
    "api:boot_modules": 1900,
    "api:boot_rss_mb": 220,
    "api:steady_state_object_growth_pct": 10.0,
    "api:steady_state_rss_growth_mb": 25.0,
    "api:soak_rss_mb": 300,
    "api:soak_total_mb": 550,
    "voice:boot_modules": 850,
    "voice:boot_rss_mb": 120,
    "voice:steady_state_object_growth_pct": 10.0,
    "voice:soak_rss_mb": 110,
    "voice:soak_total_mb": 120,
}
