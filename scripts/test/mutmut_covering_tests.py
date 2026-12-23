"""Run mutmut's two checks before the mutants over the tests that reach one, not every mapped test.

The stats run executes every mapped test once and records which of them call a
mutated function. mutmut then runs the whole list again to see it pass a second
time in one process (the clean run), and once more until something fails (the
forced fail). A test that calls no mutated function decides no verdict, so
rerunning it proves nothing.

Loaded into the mutmut process by mutation.py via PYTHONPATH, beside the other
mutmut_* patches.
"""

from __future__ import annotations

import mutmut
from mutmut import __main__ as mutmut_main

_named_tests = mutmut_main.tests_for_mutant_names


def covering_tests() -> set[str]:
    """Return every test the stats run saw call a mutated function."""
    return {test for tests in mutmut.tests_by_mangled_function_name.values() for test in tests}


def _tests_for_mutant_names(mutant_names: tuple[str, ...] | list[str]) -> set[str]:
    return _named_tests(mutant_names) if mutant_names else covering_tests()


def _run_forced_fail(runner: mutmut_main.PytestRunner) -> int:
    return runner.run_tests(mutant_name=None, tests=covering_tests())


mutmut_main.tests_for_mutant_names = _tests_for_mutant_names  # ty: ignore[invalid-assignment]  # replacing mutmut's function is the patch
mutmut_main.PytestRunner.run_forced_fail = _run_forced_fail  # ty: ignore[invalid-assignment]  # replacing mutmut's method is the patch
