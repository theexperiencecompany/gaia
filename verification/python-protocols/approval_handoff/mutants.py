"""Each change here breaks one of the approval-handoff model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a claim ignores a live lease, so a tap and the sweep both hand the decision off",
        text='    free = (row_outcome == "" and lease == "") or (lease != "" and lapsed)',
        becomes="    free = True",
        breaks="handoff_once_unless_taken_over",
    ),
    Mutant(
        change="a tap that dies frees its lease on the way out, so the decision it logged is orphaned",
        text="def crash(who: Actor) -> None:\n",
        becomes='def crash(who: Actor) -> None:\n    global lease\n    if lease == who:\n        lease = ""\n',
        breaks="a_logged_decision_is_never_orphaned",
    ),
    Mutant(
        change="the row takes the tap's own choice instead of the logged one, so it drifts from the log",
        text="        row_outcome = stands[who]",
        becomes='        row_outcome = wants[who] if wants[who] != "" else stands[who]',
        breaks="one_decision_stands",
    ),
)
