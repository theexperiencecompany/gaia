"""Each change here breaks the link-sharing model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="attaching a link makes a turned-off target live again",
        text='    if state == "none":\n        state = "live"',
        becomes='    if state != "live":\n        state = "live"',
        breaks="an_off_target_stays_off_until_the_owner_shares",
    ),
    Mutant(
        change="a link GAIA mints opens wide from the start",
        text='        access = "owner"\n        origin = "gaia"',
        becomes='        access = "wide"\n        origin = "gaia"',
        breaks="a_gaia_link_opens_for_the_owner_alone",
    ),
)
