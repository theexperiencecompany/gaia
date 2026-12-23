"""Each change here breaks the member-removal model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a failed stop is skipped over and the removal still reports success",
        text='    reported = "incomplete" if "failed" in (w, r) else "ok"',
        becomes='    reported = "ok"',
        breaks="success_means_everything_stopped",
    ),
    Mutant(
        change="the removal ends at the first failure, never attempting the second task",
        text='    if phase != "removing" or w == "running" or r == "running":',
        becomes='    if phase != "removing" or w == "running":',
        breaks="a_failure_still_attempts_the_rest",
    ),
    Mutant(
        change="the removal looks only at the first task when deciding whether it succeeded",
        text='    reported = "incomplete" if "failed" in (w, r) else "ok"',
        becomes='    reported = "incomplete" if w == "failed" else "ok"',
        breaks="success_means_everything_stopped",
    ),
)
