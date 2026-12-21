"""Each line here breaks one rule of the wait-lease model; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a claim takes the wait even when another job holds its lease",
        text='    matches = exists and row_id == 1 and (claimed == "" or claimed == actor)\n',
        becomes="    matches = exists and row_id == 1\n",
        breaks="each_ask_is_resumed_at_most_once",
    ),
    Mutant(
        change="a settle deletes the wait whoever holds its lease",
        text="    matches = exists and row_id == 1 and claimed == actor\n",
        becomes="    matches = exists and row_id == 1\n",
        breaks="a_settle_never_drops_a_newer_ask",
    ),
    Mutant(
        change="a repeat ask leaves the lease on the wait",
        text='    ask += 1\n    claimed = ""\n',
        becomes="    ask += 1\n",
        breaks="a_settle_never_drops_a_newer_ask",
    ),
)
