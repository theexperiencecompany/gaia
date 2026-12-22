"""Each line here breaks the password-change model's lock rule; check.py proves TLC catches it.

The model also fails rule 1 on today's code (see repro.py); the lock rule is listed first in
model.py, so TLC names it first when a mutant breaks both.
"""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="an UPDATE meeting the other's uncommitted row does not wait for it",
        text='    if holder != "":\n        phase[actor] = "waiting"\n        return\n    holder = actor\n',
        becomes="    holder = actor\n",
        breaks="the_credential_row_has_one_writer",
    ),
    Mutant(
        change="a commit does not release the row lock it held",
        text='    holder = ""\n    holders -= 1\n    _wake()\n',
        becomes='    holder = ""\n    _wake()\n',
        breaks="the_credential_row_has_one_writer",
    ),
)
