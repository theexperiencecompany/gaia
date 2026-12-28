"""Run mutmut's two checks before the mutants over the tests that reach one, not every mapped test.

The stats run executes every mapped test once and records which of them call a
mutated function. It was the longest part of a module whose tests reach Postgres
(2,792 tests one after another for eight modules, over eight minutes), so it runs
in the suite's own forked workers. mutmut then runs the whole list again to see it pass a second
time in one process (the clean run), and once more until something fails (the
forced fail). A test that calls no mutated function decides no verdict, so
rerunning it proves nothing.

A batch run mutates several modules at once and its stats run executes all their
mapped tests. Each module's mutants still meet only that module's own: a mutant
a neighbour's test kills would survive in the lane, which runs each module alone.

Loaded into the mutmut process by mutation.py via PYTHONPATH, beside the other
mutmut_* patches.
"""

from __future__ import annotations

from collections.abc import Iterable
import json
import os
from typing import cast

import mutmut
from mutmut import __main__ as mutmut_main
import pytest

#: Compact JSON ``{module: [test file, ...]}``: the tests mapped to each mutated module.
MAPPED_TESTS_ENV = "MUTMUT_MAPPED_TESTS"

WORKERS_ENV = "MUTMUT_MAX_CHILDREN"
WORKER_ENV = "PYTEST_XDIST_WORKER"
FUNCTIONS_PROPERTY = "mutmut_functions"

_named_tests = mutmut_main.tests_for_mutant_names


def covering_tests() -> set[str]:
    """Return every test the stats run saw call a mutated function."""
    return {test for tests in mutmut.tests_by_mangled_function_name.values() for test in tests}


def keep_mapped_tests(mapped: dict[str, list[str]]) -> None:
    """Drop every test recorded for a function of a module it is not mapped to."""
    files = {
        module.removesuffix(".py").replace("/", "."): set(tests) for module, tests in mapped.items()
    }
    for function, tests in mutmut.tests_by_mangled_function_name.items():
        allowed = files[function.rpartition(".")[0]]
        tests.intersection_update({test for test in tests if test.partition("::")[0] in allowed})


class StatsCollector:
    """mutmut's own collector, except that what a test reached travels on its report.

    A forked worker's memory is its own; its reports are what comes back.
    """

    def pytest_runtest_logstart(self, nodeid: str) -> None:
        mutmut.duration_by_test[nodeid] = 0

    def pytest_runtest_teardown(self, item: pytest.Item) -> None:
        item.user_properties.append((FUNCTIONS_PROPERTY, sorted(mutmut._stats)))
        mutmut._stats.clear()

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        mutmut.duration_by_test[report.nodeid] += report.duration
        if report.when != "teardown":
            return
        for name, functions in report.user_properties:
            if name == FUNCTIONS_PROPERTY:
                for function in cast("list[str]", functions):
                    mutmut.tests_by_mangled_function_name[function].add(report.nodeid)


def _fork_args() -> list[str]:
    """Fork the stats run, unless a lane beside this one owns the other workers' test services."""
    if WORKER_ENV in os.environ:
        return []
    return ["-p", "tests._harness.forks", "--forks", os.environ[WORKERS_ENV]]


def _run_mapped_stats(runner: mutmut_main.PytestRunner, *, tests: Iterable[str]) -> int:
    with mutmut_main.change_cwd("mutants"):
        exit_code = runner.execute_pytest(
            [*_fork_args(), *runner._pytest_args_regular_run(tests)], plugins=[StatsCollector()]
        )
    mapped = os.environ.get(MAPPED_TESTS_ENV)
    if mapped:
        keep_mapped_tests(json.loads(mapped))
    return exit_code


def _tests_for_mutant_names(mutant_names: tuple[str, ...] | list[str]) -> set[str]:
    return _named_tests(mutant_names) if mutant_names else covering_tests()


def _run_tests(
    runner: mutmut_main.PytestRunner, *, mutant_name: str | None, tests: Iterable[str]
) -> int:
    """Run one mutant's tests here, in its own child; fork the clean run, as every mutant is forked."""
    forks = [] if mutant_name else _fork_args()
    with mutmut_main.change_cwd("mutants"):
        return runner.execute_pytest([*forks, *runner._pytest_args_regular_run(tests)])


def _run_forced_fail(runner: mutmut_main.PytestRunner) -> int:
    # In this process, not forked: it loads what a test needs before every mutant's child copies it.
    with mutmut_main.change_cwd("mutants"):
        return runner.execute_pytest(runner._pytest_args_regular_run(covering_tests()))


mutmut_main.tests_for_mutant_names = _tests_for_mutant_names  # ty: ignore[invalid-assignment]  # replacing mutmut's function is the patch
mutmut_main.PytestRunner.run_stats = _run_mapped_stats  # ty: ignore[invalid-assignment]  # replacing mutmut's method is the patch
mutmut_main.PytestRunner.run_tests = _run_tests  # ty: ignore[invalid-assignment]  # replacing mutmut's method is the patch
mutmut_main.PytestRunner.run_forced_fail = _run_forced_fail  # ty: ignore[invalid-assignment]  # replacing mutmut's method is the patch
