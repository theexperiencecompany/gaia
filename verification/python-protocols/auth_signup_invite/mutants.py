"""Each line here breaks one rule of the invite model; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="the spend ignores another sign-up's uncommitted spend and the committed one",
        text='    if holder != "":\n        phase[actor] = "waiting"\n        return\n    if spent:\n        phase[actor] = "rollback"\n        return\n',
        becomes="",
        breaks="an_invite_admits_at_most_one_account",
    ),
    Mutant(
        change="a refused sign-up keeps the user row it inserted",
        text='    global holder\n    if phase[actor] != "rollback":\n        return\n    answer[actor] = "invalid"\n    phase[actor] = "done"\n',
        becomes='    global holder, users_n\n    if phase[actor] != "rollback":\n        return\n    answer[actor] = "invalid"\n    phase[actor] = "done"\n    users_n += 1\n',
        breaks="a_refused_sign_up_leaves_no_rows",
    ),
)
