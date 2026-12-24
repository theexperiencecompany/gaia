"""Each change here breaks the listener's rule; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a listener that subscribes again only waits for the next message",
        text='    if listener == "subscribed":\n        held = stored\n',
        becomes='    if listener == "subscribed":\n        held = held\n',
        breaks="a_listener_with_nothing_to_hear_holds_what_is_stored",
    ),
    Mutant(
        change="a listener catches up before its subscription holds, so a change in between is lost",
        text=(
            "def subscribe() -> None:\n    global connected, listener\n"
            '    if listener == "down":\n'
            '        connected = True\n        listener = "subscribed"\n\n\n'
            "def catch_up() -> None:\n    global held, listener\n"
            '    if listener == "subscribed":\n        held = stored\n'
        ),
        becomes=(
            "def subscribe() -> None:\n    global held, listener\n"
            '    if listener == "down":\n'
            '        held = stored\n        listener = "subscribed"\n\n\n'
            "def catch_up() -> None:\n    global connected, listener\n"
            '    if listener == "subscribed":\n        connected = True\n'
        ),
        breaks="a_listener_with_nothing_to_hear_holds_what_is_stored",
    ),
)
