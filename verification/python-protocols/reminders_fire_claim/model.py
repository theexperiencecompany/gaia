"""Reminder fire claim: one occurrence of a recurring reminder is delivered at most once.

Rules: (1) an occurrence is delivered at most once, even when two ARQ jobs for it run at once (the
startup scan plus the re-arm); (2) a late sibling job armed for an occurrence that has since re-armed
cannot fire the next one's slot or deliver the old one again.

Code (apps/api/app/services/scheduler_service.py process_task_execution), one atomic step per call:
  start   the ARQ job for occurrence 1 begins, two of them (a, b)
  read    :107 get_task, a plain read before the claim
  claim   :117 claim_task_for_execution -> reminders.py:150 UPDATE status=executing WHERE status=scheduled
          AND scheduled_at in the second the job was armed for; refused -> the job ends
  deliver :129 execute_task delivers the reminder
  rearm   :154 handle_recurring_task -> :344 set_status(scheduled, scheduled_at=next, count+1)
"""

from typing import Literal

Job = Literal["a", "b"]

status = "scheduled"  # scheduled | executing
armed = 1  # the occurrence the row is armed for
delivered = 0  # deliveries of occurrence 1

phase: dict[str, str] = {"a": "idle", "b": "idle"}


def start(job: Job) -> None:
    if phase[job] != "idle":
        return
    phase[job] = "read"


def read(job: Job) -> None:
    if phase[job] != "read":
        return
    phase[job] = "claim"


def claim(job: Job) -> None:
    global status
    if phase[job] != "claim":
        return
    if status == "scheduled" and armed == 1:
        status = "executing"
        phase[job] = "deliver"
        return
    phase[job] = "done"


def deliver(job: Job) -> None:
    global delivered
    if phase[job] != "deliver":
        return
    delivered += 1
    phase[job] = "rearm"


def rearm(job: Job) -> None:
    global status, armed
    if phase[job] != "rearm":
        return
    status = "scheduled"
    armed = 2
    phase[job] = "done"


def an_occurrence_is_delivered_at_most_once() -> bool:
    return delivered <= 1
