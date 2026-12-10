"""Run each mutant's tests in the forked child's own test-services slot, as xdist does.

mutmut forks its children without setting PYTEST_XDIST_WORKER, so every child shared
gw0's databases and one child's teardown flushed another's rows: a false kill.

Loaded into mutmut's pytest runs by mutation.py through pytest_add_cli_args; the
parent's clean and stats runs keep gw0.
"""

from __future__ import annotations

import os

from mutmut_in_test_marker import MUTANT_MARK
from worker_slot import enter_own_slot


def pytest_configure() -> None:
    if MUTANT_MARK in os.environ.get("MUTANT_UNDER_TEST", ""):
        enter_own_slot()
