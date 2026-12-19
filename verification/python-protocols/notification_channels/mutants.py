"""Each change here breaks one of the notification-channels model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="the chat channel is claimed by every attempt, so a retry sends it again",
        text="    if not claimed_chat:\n        claimed_chat = True\n        mine_chat[attempt] = True",
        becomes="    if True:\n        claimed_chat = True\n        mine_chat[attempt] = True",
        breaks="the_chat_is_attempted_at_most_once",
    ),
    Mutant(
        change="the in-app channel is claimed by every attempt, so a retry announces it again",
        text="    if not claimed_inapp:\n        claimed_inapp = True\n        mine_inapp[attempt] = True",
        becomes="    if True:\n        claimed_inapp = True\n        mine_inapp[attempt] = True",
        breaks="the_delivery_is_announced_at_most_once",
    ),
    Mutant(
        change="the announcement goes out before the delivery is stored",
        text='    phase[attempt] = "send" if mine_chat[attempt] else "record"',
        becomes='    phase[attempt] = "announce" if mine_inapp[attempt] else "record"',
        breaks="announced_only_once_stored",
    ),
    Mutant(
        change="a failed chat send abandons the attempt, so the in-app delivery is never stored",
        text='    chat_sends += 1\n    phase[attempt] = "record"',
        becomes='    chat_sends += 1\n    phase[attempt] = "done" if send[attempt] == "fails" else "record"',
        breaks="a_failed_send_never_costs_the_inapp_delivery",
    ),
)
