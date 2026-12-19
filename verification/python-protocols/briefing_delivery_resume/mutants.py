"""Each change here breaks one of the delivery model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a resumed run ignores what is recorded and sends every step again",
        text='    if not done_n:\n        pc = "notify"\n    elif not done_c:',
        becomes='    if True:\n        pc = "notify"\n    elif not done_c:',
        breaks="a_recorded_step_is_never_resent",
    ),
    Mutant(
        change="the chat post is skipped yet recorded, so the delivery completes without it",
        text='    sent_p += 1\n    pc = "rec_p"',
        becomes='    pc = "rec_p"',
        breaks="a_completed_delivery_sent_every_step",
    ),
    Mutant(
        change="the notification goes out twice in one run, with no crash to explain the repeat",
        text='    sent_n += 1\n    pc = "rec_n"',
        becomes='    sent_n += 2\n    pc = "rec_n"',
        breaks="a_crash_repeats_at_most_the_step_in_flight",
    ),
)
