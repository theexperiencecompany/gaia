"""A notification's chat message is claimed before it is sent, so a producer retry cannot resend it: it also cannot finish a send that died.

This is the notification_channels model plus the rule notifications.failed_channel_retried: a
channel claimed by an attempt that died before recording is attempted again by the retry.
TLC finds the trace: attempt a1 claims, dies; the retry a2 claims nothing, so the in-app
delivery is never stored or announced and the chat is never sent. The code's own docstring
(orchestrator.py:174) promises at-most-once, so this is a founder decision, not a plain bug.
"""

from typing import Literal

Attempt = Literal["a1", "a2"]

claimed_inapp = False
claimed_chat = False
inapp_stored = False
chat_sends = 0

phase: dict[str, str] = {"a1": "idle", "a2": "idle"}


def start(attempt: Attempt) -> None:
    if phase[attempt] != "idle":
        return
    if attempt == "a2" and phase["a1"] not in ("done", "crashed"):
        return
    phase[attempt] = "claim"


def claim(attempt: Attempt) -> None:
    global claimed_inapp, claimed_chat
    if phase[attempt] != "claim":
        return
    claimed_inapp = True
    claimed_chat = True
    phase[attempt] = "send"


def send(attempt: Attempt) -> None:
    global chat_sends
    if phase[attempt] != "send":
        return
    chat_sends += 1
    phase[attempt] = "record"


def record(attempt: Attempt) -> None:
    global inapp_stored
    if phase[attempt] != "record":
        return
    inapp_stored = True
    phase[attempt] = "done"


def crash(attempt: Attempt) -> None:
    if phase[attempt] in ("idle", "done", "crashed"):
        return
    phase[attempt] = "crashed"


def a_claimed_channel_is_never_left_unfinished() -> bool:
    nobody_working = all(p in ("idle", "done", "crashed") for p in phase.values())
    retried = phase["a2"] != "idle"
    return not (claimed_chat and not inapp_stored and nobody_working and retried)
