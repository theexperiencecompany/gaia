"""Each line here breaks one of the effect-claim model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="the claim ignores a SET NX it lost, so a rerun acts again",
        text='    if claim == "absent":\n        claim = "in_flight"',
        becomes='    if True:\n        claim = "in_flight"',
        breaks="acts_at_most_once",
    ),
    Mutant(
        change="a run whose account is refused keeps the claim, so the rerun is told to check an effect nobody made",
        text='    answer[run] = "account_refused"\n    phase[run] = "release"',
        becomes='    answer[run] = "account_refused"\n    phase[run] = "done"',
        breaks="interrupted_only_after_an_unsettled_claim",
    ),
    Mutant(
        change="keep stores a result the tool never produced, so a rerun replays an effect that never happened",
        text='        effects += 1\n        phase[run] = "keep"',
        becomes='        phase[run] = "keep"',
        breaks="replays_only_what_ran",
    ),
)
