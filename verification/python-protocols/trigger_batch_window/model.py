"""One drain job per batch window, and events that land mid-run get a follow-up run.

Rules: (1) events landing while a window's drain job is queued or running schedule no second job
(ARQ's job id collapses them); (2) once the run ends and nothing is queued, nothing stays buffered:
an event that landed mid-run owns a follow-up run.

Why: a busy inbox posts one event per email; a job per event is 56 agent runs in three minutes, and
an event stranded behind a job id still held by a finished run waits for the next email, maybe never.

Code, one atomic step each (apps/api/app/):
  event     services/triggers/batching.py:150 buffer_batch_event via buffer_trigger_event (:215): RPUSH,
            then enqueue under job_id trigger_batch:<workflow>; a held id deduplicates (job is None)
  start     workers/tasks/workflow_tasks.py:2125 _drain_trigger_events: the queued job takes the batch
  end       workflow_tasks.py:2172 finally -> _reschedule_refill_safe -> batching.py:320 reschedule_if_refilled:
            LLEN > 0 enqueues a follow-up under a fresh id; then ARQ frees the run's id
Not modelled: an event between the end's LLEN and ARQ freeing the id (it rides the buffer until the next event).
"""

from typing import Literal

Event = Literal["a", "b"]

buffer: list[str] = []
window = "none"  # none | queued | running
jobs_in_window = 0
refill_jobs = 0
pushed: list[str] = []


def event(which: Event) -> None:
    global window, jobs_in_window
    if which in pushed:
        return
    pushed.append(which)
    buffer.append(which)
    if window == "none":
        window = "queued"
        jobs_in_window += 1


def start() -> None:
    global window, buffer
    if window != "queued":
        return
    window = "running"
    buffer = []


def end() -> None:
    global window, refill_jobs, jobs_in_window
    if window != "running":
        return
    if len(buffer) > 0:
        refill_jobs += 1
    window = "none"
    jobs_in_window = 0


def one_job_per_window() -> bool:
    return jobs_in_window <= 1


def nothing_stranded_when_idle() -> bool:
    return window != "none" or refill_jobs > 0 or len(buffer) == 0
