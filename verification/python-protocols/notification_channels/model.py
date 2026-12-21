"""A notification is stored once and sent at most once per channel, however often its producer retries.

Rules: (1) the chat message of a notification (a Telegram ping) is attempted at most once, and its
in-app delivery announced at most once, across every attempt of the producer; (2) the in-app
delivery is announced only after it is stored; (3) one channel's failed send never keeps the
in-app delivery from being stored and announced.

Why: reminders retry as whole jobs (a worker deploy mid-run, a task error) and a duplicate
reminder or a second Telegram ping is the loudest bug there is.

Code (apps/api/app/services/notification/orchestrator.py), one atomic step per transaction or call:
  start      :194 notify, attempt k after attempt k-1 ended or died (a retried job)
  claim      :147 _claim, one transaction: insert the record if absent, then claim each channel
             (db/repositories/notifications.py:265 claim_channel: only the first claim wins)
  send       :208 _deliver_via_channel: the chat adapter's one send; an error it raises becomes the
             channel's failed outcome (:272)
  record     :159 _record_outcomes, one transaction: each outcome, the in-app delivery, the status
  announce   :200 the websocket event "notification.delivered", only when this attempt claimed the
             in-app channel
  crash      a process dying between any two steps
Not modelled: the other chat apps and push (each is the same claim, send, record); the claim of a
channel that is not named.
"""

from typing import Literal

Attempt = Literal["a1", "a2"]
Send = Literal["delivered", "fails"]

claimed_inapp = False
claimed_chat = False
chat_sends = 0
inapp_stored = False
announced = 0

phase: dict[str, str] = {"a1": "idle", "a2": "idle"}
send: dict[str, str] = {"a1": "", "a2": ""}
mine_inapp: dict[str, bool] = {"a1": False, "a2": False}
mine_chat: dict[str, bool] = {"a1": False, "a2": False}


def start(attempt: Attempt, outcome: Send) -> None:
    if phase[attempt] != "idle":
        return
    if attempt == "a2" and phase["a1"] not in ("done", "crashed"):
        return
    send[attempt] = outcome
    phase[attempt] = "claim"


def claim(attempt: Attempt) -> None:
    global claimed_inapp, claimed_chat
    if phase[attempt] != "claim":
        return
    if not claimed_inapp:
        claimed_inapp = True
        mine_inapp[attempt] = True
    if not claimed_chat:
        claimed_chat = True
        mine_chat[attempt] = True
    phase[attempt] = "send" if mine_chat[attempt] else "record"


def send_chat(attempt: Attempt) -> None:
    global chat_sends
    if phase[attempt] != "send":
        return
    chat_sends += 1
    phase[attempt] = "record"


def record(attempt: Attempt) -> None:
    global inapp_stored
    if phase[attempt] != "record":
        return
    if mine_inapp[attempt]:
        inapp_stored = True
    phase[attempt] = "announce" if mine_inapp[attempt] else "done"


def announce(attempt: Attempt) -> None:
    global announced
    if phase[attempt] != "announce":
        return
    announced += 1
    phase[attempt] = "done"


def crash(attempt: Attempt) -> None:
    if phase[attempt] in ("idle", "done", "crashed"):
        return
    phase[attempt] = "crashed"


def the_chat_is_attempted_at_most_once() -> bool:
    return chat_sends <= 1


def the_delivery_is_announced_at_most_once() -> bool:
    return announced <= 1


def announced_only_once_stored() -> bool:
    return announced == 0 or inapp_stored


def a_failed_send_never_costs_the_inapp_delivery() -> bool:
    finished = any(phase[a] == "done" and mine_inapp[a] for a in ("a1", "a2"))
    return not finished or inapp_stored
