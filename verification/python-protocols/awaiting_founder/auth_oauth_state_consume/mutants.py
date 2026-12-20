"""Each change here breaks the OAuth-state model's rule; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a callback that reads an empty token is admitted anyway",
        text='    phase[tap] = "delete" if stored else "done"',
        becomes='    phase[tap] = "delete"',
        breaks="one_callback_per_token",
    ),
    Mutant(
        change="the delete is skipped, so the token never dies",
        text="    stored = False\n    admitted += 1",
        becomes="    admitted += 1",
        breaks="one_callback_per_token",
    ),
)
