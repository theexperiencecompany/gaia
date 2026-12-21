"""Each line here breaks one of the webhook-claim model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="the claim inserts over a committed row (no unique webhook_id), so a redelivery acts again",
        text='    if row != "absent":\n        phase[delivery] = "rollback" if fault == "after" else "commit"\n        return\n',
        becomes="",
        breaks="acted_at_most_once",
    ),
    Mutant(
        change="a delivery waiting on another's claim answers 'already processed' at once, before that claim commits",
        text='    if holder != "":\n        phase[delivery] = "waiting"\n        return\n',
        becomes='    if holder != "":\n        phase[delivery] = "commit"\n        return\n',
        breaks="ignored_only_after_a_recorded_outcome",
    ),
    Mutant(
        change="a delivery whose COMMIT never reached the server keeps its claim row, so the redelivery is refused",
        text='    if fault != "before":\n        row = "recorded"\n',
        becomes='    row = "recorded" if fault != "before" else "claimed"\n',
        breaks="no_claim_without_its_outcome",
    ),
)
