"""run.py --staged, the commit hook: quick for one file, and every rule it leaves out still runs in CI."""

from pathlib import Path
import resource
import subprocess
import sys

import run

REPO_ROOT = Path(__file__).resolve().parents[2]
ONE_FILE = "apps/api/app/core/provider_registration.py"
# 0.3 s on a laptop. The rules that index the whole app took 17 s here, on every commit.
CPU_BUDGET_SECONDS = 4.0


def _children_cpu() -> float:
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def _lint_one_staged_file() -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "tools/lints/run.py", "--staged", ONE_FILE],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_one_staged_file_is_checked_within_its_cpu_budget() -> None:
    # A fresh checkout has no apps/api/.lint_cache, and only its first commit pays to build it.
    _lint_one_staged_file()
    before = _children_cpu()

    done = _lint_one_staged_file()

    spent = _children_cpu() - before
    assert done.returncode == 0, done.stderr
    assert spent < CPU_BUDGET_SECONDS, (
        f"the commit hook's lints took {spent:.1f} s of CPU for one file: "
        "a rule that reads the whole app belongs in run.py's _WHOLE_APP_RULES"
    )


def test_only_the_named_rules_wait_for_pre_push_and_ci() -> None:
    left_out = {rule.__name__ for rule in run._rules(staged=False)} - {
        rule.__name__ for rule in run._rules(staged=True)
    }

    assert left_out == run._WHOLE_APP_RULES
    assert run._rules(staged=False) == run.RULES
