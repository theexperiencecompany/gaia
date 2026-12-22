"""Each change here breaks one of the approval-redeem model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="the claim ignores that the action already started, so two redeems both dispatch",
        text='    if row_outcome == "approve" and action == "":',
        becomes='    if row_outcome == "approve":',
        breaks="the_action_starts_at_most_once",
    ),
    Mutant(
        change="neither the check nor the claim looks at the decision, so a stopped approval still starts",
        text='    if log_decision != "approve":\n        phase[who] = "done"\n        return\n    late[who] = stopped\n    phase[who] = "done" if stopped else "claim"\n\n\ndef claim(who: Redeemer) -> None:\n    global action\n    if phase[who] != "claim":\n        return\n    if row_outcome == "approve" and action == "":',
        becomes='    late[who] = stopped\n    phase[who] = "done" if stopped else "claim"\n\n\ndef claim(who: Redeemer) -> None:\n    global action\n    if phase[who] != "claim":\n        return\n    if action == "":',
        breaks="only_a_logged_yes_starts_it",
    ),
    Mutant(
        change="a redeem finishes whatever the row says, overwriting the reconciler's verdict",
        text='    if action == "executing":\n        action = "executed" if tool[who] == "acts" else "unknown"',
        becomes='    if True:\n        action = "executed" if tool[who] == "acts" else "unknown"',
        breaks="its_end_is_recorded_once",
    ),
    Mutant(
        change="the check ignores a Stop logged after the yes, so the late redeem runs",
        text='    phase[who] = "done" if stopped else "claim"',
        becomes='    phase[who] = "claim"',
        breaks="a_check_after_a_stop_refuses",
    ),
)
