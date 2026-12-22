"""Each line here breaks one of the scheduled-fire model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="the claim matches on the occurrence alone, not status='scheduled', so a second job claims a running fire",
        text='    return status == "scheduled" and next_run == "T1"',
        becomes='    return next_run == "T1"',
        breaks="one_run_per_occurrence",
    ),
    Mutant(
        change="the claim does not pin the occurrence, so the stale T1 job claims the re-armed T2 row",
        text='    return status == "scheduled" and next_run == "T1"',
        becomes='    return status == "scheduled"',
        breaks="one_run_per_occurrence",
    ),
    Mutant(
        change="a claim that waited on another's lock writes without re-checking the row (a lost update)",
        text='            if kind[waiter] == "claim" and not _claimable():\n                pending_status = ""',
        becomes='            if False:\n                pending_status = ""',
        breaks="one_run_per_occurrence",
    ),
    Mutant(
        change="a claim that finds the row locked gives up (NOWAIT / SKIP LOCKED), so a claim that then rolls back drops the occurrence",
        text='    if holder != "":\n        phase[actor] = "waiting"\n        return\n',
        becomes='    if holder != "" and kind[actor] == "claim":\n        phase[actor] = "commit"\n        return\n    if holder != "":\n        phase[actor] = "waiting"\n        return\n',
        breaks="refused_only_after_a_claim",
    ),
)
