"""Brief delivery: a run that dies mid-delivery is resumed without repeating a step it recorded.

Rules: (1) a step recorded as done is never sent again; (2) a completed delivery sent every step
at least once (a step is recorded only after it was sent); (3) a crash costs at most one repeat of
the step in flight, which the step's own key (notification id, notice id) absorbs.

Why: a brief is a push notification, an email, a message in the Briefings conversation and a chat
post; a retry that resent them all would ping the user several times for one brief, and a record
written before its send would lose a step for good.

Code (apps/api/app/services/briefing/delivery.py deliver_brief :161-192), one step per await,
for a brief pushed to chat; a run starts by skipping every step already in plan.done:
  notify      :169 _notify (in-app, email); recorded by the next record
  rec_n       :172 _record_steps NOTIFICATION, before the conversation post
  conv        :174 post_brief_message
  rec_c       :180 _record_steps CONVERSATION, before the chat post
  chat        :183 _post_to_chat
  rec_p       :198 _complete -> _record_steps CHAT
  complete    :199 complete_delivery (and the held results, draws, shown items, settlement)
  crash       the process dying anywhere; the next run (start) resumes from the recorded steps
"""

done_n = False
done_c = False
done_p = False
completed = False
sent_n = 0
sent_c = 0
sent_p = 0
crashes = 0
resent_a_recorded_step = False
pc = "idle"


def start() -> None:
    global pc
    if pc != "idle" or completed:
        return
    if not done_n:
        pc = "notify"
    elif not done_c:
        pc = "conv"
    elif not done_p:
        pc = "chat"
    else:
        pc = "complete"


def notify() -> None:
    global pc, sent_n, resent_a_recorded_step
    if pc != "notify":
        return
    if done_n:
        resent_a_recorded_step = True
    sent_n += 1
    pc = "rec_n"


def rec_n() -> None:
    global pc, done_n
    if pc != "rec_n":
        return
    done_n = True
    pc = "conv"


def conv() -> None:
    global pc, sent_c, resent_a_recorded_step
    if pc != "conv":
        return
    if done_c:
        resent_a_recorded_step = True
    sent_c += 1
    pc = "rec_c"


def rec_c() -> None:
    global pc, done_c
    if pc != "rec_c":
        return
    done_c = True
    pc = "chat"


def chat() -> None:
    global pc, sent_p, resent_a_recorded_step
    if pc != "chat":
        return
    if done_p:
        resent_a_recorded_step = True
    sent_p += 1
    pc = "rec_p"


def rec_p() -> None:
    global pc, done_p
    if pc != "rec_p":
        return
    done_p = True
    pc = "complete"


def complete() -> None:
    global pc, completed
    if pc != "complete":
        return
    completed = True
    pc = "idle"


def crash() -> None:
    global pc, crashes
    if pc == "idle" or crashes >= 2:
        return
    crashes += 1
    pc = "idle"


def a_recorded_step_is_never_resent() -> bool:
    return not resent_a_recorded_step


def a_completed_delivery_sent_every_step() -> bool:
    return not completed or (sent_n >= 1 and sent_c >= 1 and sent_p >= 1)


def a_crash_repeats_at_most_the_step_in_flight() -> bool:
    return sent_n <= 1 + crashes and sent_c <= 1 + crashes and sent_p <= 1 + crashes
