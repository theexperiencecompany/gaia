"""Each line here breaks one of the two-seller model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a lapse pauses without asking whether the other seller is still paid",
        text='    phase[change] = "settle" if _paid() else "switch_off"\n',
        becomes='    phase[change] = "switch_off"\n',
        breaks="whoever_pays_keeps_their_automation",
    ),
    Mutant(
        change="reports do not wait for each other, so a pause runs before the resume written first",
        text="    if _committing():\n        waiting = by\n        return\n",
        becomes="",
        breaks="whoever_pays_keeps_their_automation",
    ),
    Mutant(
        change="a lapse switches nothing off",
        text='    workflow = "off"\n    phase[change] = "settle"\n',
        becomes='    phase[change] = "settle"\n',
        breaks="nobody_who_stopped_paying_keeps_it",
    ),
)
