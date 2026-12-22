"""Each change here breaks the OAuth-state model's rule; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="the token is read but never deleted, so every callback is admitted",
        text="    if stored:\n        stored = False\n        admitted += 1",
        becomes="    if stored:\n        admitted += 1",
        breaks="one_callback_per_token",
    ),
    Mutant(
        change="a callback that reads an empty token is admitted anyway",
        text="    if stored:\n        stored = False\n        admitted += 1",
        becomes="    stored = False\n    admitted += 1",
        breaks="one_callback_per_token",
    ),
)
