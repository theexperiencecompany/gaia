"""Each line here breaks one of the account-deletion model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a restore takes the row back whatever its attempts, so it answers ok over an erased account",
        text='    if attempts != 0:\n        restorer = "look"\n        return\n',
        becomes="",
        breaks="restored_means_nothing_was_erased",
    ),
    Mutant(
        change="a restore that waited out a claim deletes the row without checking its attempts again",
        text='        restorer = "commit" if attempts == 0 else "look"',
        becomes='        restorer = "commit"',
        breaks="restored_means_nothing_was_erased",
    ),
    Mutant(
        change="a restore gives up when a claim holds the row, before that claim has committed",
        text='        restorer = "wait_row"\n        return\n',
        becomes='        restorer = "look"\n        return\n',
        breaks="refused_only_once_erasing_started",
    ),
    Mutant(
        change="a claim takes no lease, so a second run erases the account beside the first",
        text='    if row == "waiting" and not held and row_lock == "":',
        becomes='    if row == "waiting" and row_lock == "":',
        breaks="one_run_erases_at_a_time",
    ),
    Mutant(
        change="a failed run drops the waiting row, so nothing ever finishes the half-erased account",
        text='    if phase[run] != "commit_fail":\n        return\n    phase[run] = "done"\n',
        becomes='    global row\n    if phase[run] != "commit_fail":\n        return\n    phase[run] = "done"\n    row = "gone"\n',
        breaks="never_forgotten",
    ),
)
