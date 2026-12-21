"""Each change here breaks one of the counter-cap model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="the month commit skips its re-check (relies on the snapshot), so racing requests pass the month limit",
        text='    if month >= MONTH_LIMIT:\n        refused_by[req] = "month"\n        phase[req] = "done"\n        return\n    if month != watched[req]:\n        watched[req] = month\n        return\n    month += 1',
        becomes="    month += 1",
        breaks="counters_within_limits",
    ),
    Mutant(
        change="the snapshot refuses a request on the wrong window's counter, so a refusal is not earned",
        text='    if day >= DAY_LIMIT:\n        refused_by[req] = "day"\n        phase[req] = "done"\n        return\n    phase[req] = "snap_month"',
        becomes='    if month >= MONTH_LIMIT:\n        refused_by[req] = "day"\n        phase[req] = "done"\n        return\n    phase[req] = "snap_month"',
        breaks="refusal_is_earned",
    ),
)
