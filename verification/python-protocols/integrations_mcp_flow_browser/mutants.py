"""Each change here breaks the MCP-flow model's rule; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="any browser with some cookie completes the flow, not just the bound one",
        text='    if who == "owner" or bound == who or (who == "other_b1" and bound == "b1"):',
        becomes='    if who == "owner" or who != "other":',
        breaks="no_stranger_completes",
    ),
    Mutant(
        change="a signed-in user other than the starter completes the flow",
        text='    if who == "owner" or bound == who or (who == "other_b1" and bound == "b1"):',
        becomes='    if who == "owner" or who == "other" or bound == who:',
        breaks="no_stranger_completes",
    ),
)
