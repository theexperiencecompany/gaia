"""Each change here breaks one of the unit's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="the unit commits after a caught failure, which Postgres answers with a rollback",
        text='    if aborted:\n        unit = "undone"\n        return\n    unit = "saved"\n    saved = saved + written\n',
        becomes='    unit = "saved"\n    saved = saved if aborted else saved + written\n',
        breaks="success_saved_every_write",
    ),
    Mutant(
        change="a step of an undone unit goes on in a transaction of its own",
        text="        step_refused = True\n        return\n",
        becomes='        saved = saved + ["later"]\n',
        breaks="an_undone_unit_saved_nothing",
    ),
    Mutant(
        change="the after-commit effects run before the commit is known to stand",
        text='    if aborted:\n        unit = "undone"\n        return\n    unit = "saved"\n',
        becomes='    if aborted:\n        unit = "undone"\n        effects += 1\n        return\n    unit = "saved"\n',
        breaks="an_effect_only_for_saved_writes",
    ),
)
