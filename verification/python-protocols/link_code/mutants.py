"""Each change here breaks one of the link-code model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a tap that lost SET NX takes the claim anyway, so both taps link",
        text='    if claim == "":\n        claim = "held"\n        phase[tap] = "get_payload"',
        becomes='    if True:\n        claim = "held"\n        phase[tap] = "get_payload"',
        breaks="links_at_most_once",
    ),
    Mutant(
        change="a refused tap keeps its claim, so the retry it asks for finds the code taken",
        text='    if phase[tap] == "release_refused":\n        claim = ""',
        becomes='    if phase[tap] == "release_refused":\n        claim = "held"',
        breaks="a_refused_code_stays_redeemable",
    ),
    Mutant(
        change="a tap that lost to a live twin reads it as nobody, so it is told a live code expired",
        text='        in_flight[tap] = claim == "held"',
        becomes="        in_flight[tap] = False",
        breaks="expired_only_when_spent_or_gone",
    ),
)
