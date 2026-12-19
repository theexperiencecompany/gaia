"""Each line here breaks one rule of the account-connect model; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a connect does not wait for the other's advisory lock",
        text='    if lock_holder != "":\n        phase[actor] = "waiting"\n        return\n    lock_holder = actor\n',
        becomes="    lock_holder = actor\n",
        breaks="advisory_lock_is_exclusive",
    ),
    Mutant(
        change="a connect reads the account list before it takes the lock",
        text='    if phase[actor] != "read":\n        return\n    if actor == "r":',
        becomes='    if phase[actor] not in ("read", "waiting"):\n        return\n    if actor == "r":',
        breaks="both_connected_accounts_survive",
    ),
    Mutant(
        change="a reconnect commits without owing the replaced account's revoke",
        text="        owed = True\n",
        becomes="        owed = owed\n",
        breaks="a_swap_owes_its_revoke_with_it",
    ),
)
