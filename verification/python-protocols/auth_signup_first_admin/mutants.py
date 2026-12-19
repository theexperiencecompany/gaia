"""Each line here breaks one rule of the first-sign-up model; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="the credential insert ignores the other sign-up's uncommitted admin slot",
        text='    if holder != "":\n        phase[actor] = "waiting"\n        return\n    if admin:\n',
        becomes="    if admin:\n",
        breaks="at_most_one_account_is_created",
    ),
    Mutant(
        change="a refused sign-up keeps the user row it inserted",
        text='    global holder\n    if phase[actor] != "rollback":\n        return\n    answer[actor] = "closed"\n    phase[actor] = "done"\n',
        becomes='    global holder, users_n\n    if phase[actor] != "rollback":\n        return\n    answer[actor] = "closed"\n    phase[actor] = "done"\n    users_n += 1\n',
        breaks="a_refused_sign_up_leaves_no_user",
    ),
)
