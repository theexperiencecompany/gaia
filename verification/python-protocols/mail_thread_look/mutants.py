"""Each line here breaks one of the mail-thread model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a look does not check what was dealt with, so a second event for a message has it answered again",
        text='    phase = "finish" if last == newest else "think"\n',
        becomes='    phase = "think"\n',
        breaks="each_message_is_dealt_with_once",
    ),
    Mutant(
        change="the draft is changed as it was read, seconds before, without asking again",
        text="    if _standing() != standing:\n        return\n",
        becomes="",
        breaks="the_users_words_stay",
    ),
    Mutant(
        change="a draft a broken-off run left counts as none, so the next run saves another beside it",
        text='    return "ours" if draft == "gaia" and known else "theirs"\n',
        becomes="""    if draft == "gaia":
        return "ours" if known else "none"
    return "theirs"
""",
        breaks="one_draft_at_most",
    ),
    Mutant(
        change="a run that ends takes with it an event heard while it went on, for mail it never read",
        text="""def finish() -> None:
    if phase != "finish":
        return
""",
        becomes="""def finish() -> None:
    global event, woken
    if phase != "finish":
        return
    event = False
    woken = False
""",
        breaks="no_message_is_forgotten",
    ),
)
