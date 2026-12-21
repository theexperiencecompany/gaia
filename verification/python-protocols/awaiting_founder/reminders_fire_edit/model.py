"""Reminder fire vs. the user's edits: a fire's write-back must not undo a cancel, a pause or an edit made during it.

Rules: (1) a reminder the user cancelled stays cancelled; (2) one the user paused stays paused;
(3) an edit to the repeat made while a fire runs decides the next fire. All three fail: see repro_test.py.

Code (apps/api/app/services/scheduler_service.py + reminder_service.py + db/repositories/reminders.py):
  read    scheduler_service.py:107 get_task snapshot (repeat, stop_after, max_occurrences) before the claim
  claim   reminders.py:167 status scheduled -> executing
  deliver scheduler_service.py:129 execute_task
  rearm   :230 next fire from the SNAPSHOT's repeat, :344 set_status(scheduled) by id alone (reminders.py:199)
  cancel  scheduler_service.py:180 -> set_status(cancelled, user_id): no status guard
  pause   reminder_service.py:169 _apply_update(status=paused): no status guard
  edit    reminder_tool.py update_reminder_tool -> update_for_user(repeat): row only, no re-plan
"""

status = "scheduled"
repeat_row = 0
snapshot = 0
armed_for = 0
pc = "idle"
cancelled_by_user = False
paused_by_user = False
edited_during_fire = False


def read() -> None:
    global snapshot, pc
    if pc != "idle":
        return
    snapshot = repeat_row
    pc = "claim"


def claim() -> None:
    global status, pc
    if pc != "claim":
        return
    if status == "scheduled":
        status = "executing"
        pc = "deliver"
        return
    pc = "done"


def deliver() -> None:
    global pc
    if pc != "deliver":
        return
    pc = "rearm"


def rearm() -> None:
    global status, armed_for, pc
    if pc != "rearm":
        return
    status = "scheduled"
    armed_for = snapshot
    pc = "done"


def user_cancel() -> None:
    global status, cancelled_by_user
    if cancelled_by_user or paused_by_user:
        return
    status = "cancelled"
    cancelled_by_user = True


def user_pause() -> None:
    global status, paused_by_user
    if cancelled_by_user or paused_by_user:
        return
    status = "paused"
    paused_by_user = True


def user_edit() -> None:
    global repeat_row, edited_during_fire
    if repeat_row == 1:
        return
    repeat_row = 1
    edited_during_fire = pc in ("claim", "deliver", "rearm")


def a_cancel_sticks() -> bool:
    return not (cancelled_by_user and status == "scheduled")


def a_pause_sticks() -> bool:
    return not (paused_by_user and status == "scheduled")


def an_edit_during_a_fire_decides_the_next_fire() -> bool:
    return not (
        pc == "done" and edited_during_fire and status == "scheduled" and armed_for != repeat_row
    )
