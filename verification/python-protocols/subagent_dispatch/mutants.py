"""Each change here breaks one of the subagent-dispatch model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a replay that lost the dispatch claim dispatches anyway, starting a second run",
        text='    if dispatch_claim:\n        answer[attempt] = "ack"',
        becomes='    if False:\n        answer[attempt] = "ack"',
        breaks="starts_at_most_once",
    ),
    Mutant(
        change="a busy refusal keeps the dispatch claim, so every replay acknowledges a run that never started",
        text='    dispatch_claim = False\n    answer[attempt] = "busy"',
        becomes='    answer[attempt] = "busy"',
        breaks="a_busy_refusal_frees_the_call",
    ),
    Mutant(
        change="the run is acknowledged before it is started, and a stop in between drops it",
        text='    if stop[attempt]:\n        phase[attempt] = "dereg_map"\n        return',
        becomes='    if stop[attempt]:\n        answer[attempt] = "ack"\n        phase[attempt] = "dereg_map"\n        return',
        breaks="acknowledges_only_a_started_run",
    ),
)
