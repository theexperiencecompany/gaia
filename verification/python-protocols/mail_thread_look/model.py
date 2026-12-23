"""A followed mail thread: every message is dealt with once, and the user's own words are never touched.

Rules: (1) each message on the thread is dealt with by at most one look, and the user is told of it
at most once; (2) a draft the user wrote or edited is never changed, and GAIA never saves a second
draft beside one; (3) a message nobody has dealt with always has something that will look at it.
Why: an edited reply overwritten, or two drafts of one reply, is a mail the user did not mean to
send; a message told twice is noise, and one forgotten is an answer that never comes.

Code (apps/api/app/services/tasks/, one run of a thread's task; the engine starts one at a time):
  start    engine/starting.py _start_trigger or _start_retry, both through _open
  look     jobs/mail_thread/facts.py gather: read_head, then kept.last_message_id says if it is news
  think    services/checked_call.py: the one question to the model, seconds long
  change   jobs/mail_thread/drafts.py change_draft: read_head again, then create or update the draft
  settle   jobs/mail_thread/acting.py _settle: one transaction under the task's lock
  finish   engine/finishing.py finish: the run's events are handled
Around it: arrive (Gmail's event is heard, or lost), dawn (jobs/mail_thread/sweep.py _read_one,
which tells the task of an unread message as its event would have),
touch (the user edits the draft, or writes one), and crash (the worker dies; engine/finishing.py
close_lost gives the events back and plans a retry, because a run marked as a job may be done again).

Not modelled: change's read and write are one step, since Gmail has no conditional write and the
gap is one request; the user closing the task (_settle re-reads it under the lock); nudges,
questions and closing days, which are times and not races.
"""

from typing import Literal

Source = Literal["event", "retry"]

newest = 1  # the newest message on the thread
last = 0  # kept.last_message_id: the newest message a look has dealt with
draft = "none"  # the draft on the thread: none | gaia | user
known = False  # the kept row names a draft of GAIA's; its message id still matches only while draft is gaia

event = True  # an event waits for a run
woken = True  # the listener that heard it is due: a run may start for it
retry = False  # a run that broke off is to be done again
unswept = False  # a message came that no morning read has seen yet

phase = "idle"
held = False  # the live run holds the events that waited
seen = 0  # the newest message the live run read
standing = ""  # whose the draft was when it read: none | ours | theirs
wrote = False

dealt_1 = 0  # looks that settled on each message
dealt_2 = 0
overwrote_the_user = False
second_draft = False
crashes_left = 1
touches_left = 1


def _standing() -> str:
    if draft == "none":
        return "none"
    return "ours" if draft == "gaia" and known else "theirs"


def arrive(heard: bool) -> None:
    global newest, event, woken, unswept
    if newest != 1:
        return
    newest = 2
    unswept = True
    if heard:
        event = True
        woken = True


def dawn() -> None:
    global event, woken, unswept
    if not unswept:
        return
    unswept = False
    if last != newest:
        event = True
        woken = True


def touch() -> None:
    global draft, touches_left
    if touches_left == 0:
        return
    touches_left -= 1
    draft = "user"


def start(what: Source) -> None:
    global phase, held, event, woken, retry
    due = woken if what == "event" else retry
    if phase != "idle" or not due:
        return
    # Whatever starts a run, it takes along every event that waits and stands in for a retry.
    held = event
    event = False
    woken = False
    retry = False
    phase = "look"


def read() -> None:
    global phase, seen, standing
    if phase != "look":
        return
    seen = newest
    standing = _standing()
    phase = "finish" if last == newest else "think"


def think() -> None:
    global phase
    if phase != "think":
        return
    phase = "settle" if standing == "theirs" else "change"


def change() -> None:
    global phase, draft, wrote, overwrote_the_user, second_draft
    if phase != "change":
        return
    phase = "settle"
    if _standing() != standing:
        return
    if draft == "user":
        overwrote_the_user = True
    if standing == "none" and draft != "none":
        second_draft = True
    draft = "gaia"
    wrote = True


def settle() -> None:
    global phase, last, known, dealt_1, dealt_2
    if phase != "settle":
        return
    if seen == 1:
        dealt_1 += 1
    else:
        dealt_2 += 1
    last = seen
    known = wrote or (known and standing == "ours")
    phase = "finish"


def _end_run() -> None:
    global phase, held, seen, standing, wrote
    phase = "idle"
    held = False
    seen = 0
    standing = ""
    wrote = False


def finish() -> None:
    if phase != "finish":
        return
    _end_run()


def crash() -> None:
    global event, retry, crashes_left
    if phase == "idle" or crashes_left == 0:
        return
    crashes_left -= 1
    retry = True
    # The retry takes them along, so they wake nothing themselves.
    if held:
        event = True
    _end_run()


def each_message_is_dealt_with_once() -> bool:
    return dealt_1 <= 1 and dealt_2 <= 1


def the_users_words_stay() -> bool:
    return not overwrote_the_user


def one_draft_at_most() -> bool:
    return not second_draft


def no_message_is_forgotten() -> bool:
    return last == newest or woken or retry or unswept or phase != "idle"
