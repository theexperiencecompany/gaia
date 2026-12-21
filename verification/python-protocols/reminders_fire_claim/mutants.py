"""Each change here breaks the reminder-claim model's rule; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="the claim ignores the status, so two jobs for one occurrence both deliver",
        text='    if status == "scheduled" and armed == 1:',
        becomes="    if armed == 1:",
        breaks="an_occurrence_is_delivered_at_most_once",
    ),
    Mutant(
        change="the claim ignores the occurrence, so a late sibling delivers the old occurrence again",
        text='    if status == "scheduled" and armed == 1:',
        becomes='    if status == "scheduled":',
        breaks="an_occurrence_is_delivered_at_most_once",
    ),
)
