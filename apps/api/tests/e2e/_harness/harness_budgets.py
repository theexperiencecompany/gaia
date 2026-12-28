"""Read the frozen harness budget ceilings from scripts/ci/baselines/harness-budgets.txt.

Keeping the limits in a ratchet baseline file means raising any ceiling requires
explicit founder approval under scripts/ci/baselines.py growth, while lowering
a ceiling after an optimization is always allowed and locks in the gain.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

_BUDGET_FILE = (
    Path(__file__).resolve().parents[5] / "scripts" / "ci" / "baselines" / "harness-budgets.txt"
)
_PREFIX = "max:"


@cache
def load_harness_budgets() -> dict[str, int]:
    """Return every max:<key>=<int> ceiling declared in harness-budgets.txt."""
    budgets: dict[str, int] = {}
    for raw in _BUDGET_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if not line.startswith(_PREFIX) or "=" not in line:
            raise ValueError(f"Malformed harness budget line in {_BUDGET_FILE}: {raw!r}")
        key, value = line[len(_PREFIX) :].split("=", 1)
        budgets[key.strip()] = int(value.strip())
    return budgets


def harness_budget(key: str) -> int:
    """Return the frozen integer ceiling for key, raising KeyError if missing."""
    return load_harness_budgets()[key]
