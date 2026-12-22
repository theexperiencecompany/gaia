"""Each line here breaks the retention model's rule 2; check.py proves TLC catches it.

The model also fails rule 1 on today's code (see repro.py); rule 2 is listed first in model.py,
so TLC names it first when a mutant breaks both.
"""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a commit whose reply was lost counts the rule as purged twice",
        text='    if fault != "none":\n        raised = True\n        stage = "done"\n        return\n',
        becomes='    if fault != "none":\n        raised = True\n        committed += 2\n        stage = "done"\n        return\n',
        breaks="purged_only_after_commit",
    ),
)
