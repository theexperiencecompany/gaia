"""Each change here breaks the primary-change model's rule; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a successful registration still leaves the workflow on the old account",
        text='    if works:\n        registered_on = "new"',
        becomes='    if works:\n        registered_on = "old"',
        breaks="workflow_follows_primary",
    ),
    Mutant(
        change="the move is never attempted",
        text='    if phase != "saved":\n        return\n    if works:',
        becomes='    if phase != "saved":\n        return\n    if False:',
        breaks="workflow_follows_primary",
    ),
)
