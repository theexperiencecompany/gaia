"""A trigger batch: events buffer in a Redis list and one run drains them, read-and-delete.

Rules: (1) no buffered event is lost: each is in the buffer, in a drain's batch, or delivered;
(2) no event is delivered twice, however the drains interleave with later events.

Why: a busy inbox posts one event per email while a run is mid-drain. A drain that drops one loses
an email's digest; one that leaves it behind sends it twice.

Code, one atomic step each (apps/api/app/services/triggers/):
  push    batching.py:150 buffer_batch_event, RPUSH one event onto trigger_batch:<workflow>
  drain   batching.py:249 drain_trigger_batch, LRANGE + DEL in one MULTI/EXEC transaction
  finish  workers/tasks/workflow_tasks.py:1520 the run that consumed the batch ends
Not modelled: ARQ's job scheduling (the drain job's id dedupe), which the refill model would own.
"""

from typing import Literal

Event = Literal["a", "b"]

buffer: list[str] = []
taken: list[str] = []
delivered: list[str] = []
pushed: list[str] = []
drains = 0


def push(event: Event) -> None:
    if event in pushed:
        return
    pushed.append(event)
    buffer.append(event)


def drain() -> None:
    global buffer, taken, drains
    if taken or drains >= 2:
        return
    drains += 1
    taken = taken + buffer
    buffer = []


def finish() -> None:
    global taken, delivered
    if not taken:
        return
    delivered = delivered + taken
    taken = []


def no_event_lost() -> bool:
    return all(e in buffer or e in taken or e in delivered for e in pushed)


def none_delivered_twice() -> bool:
    seen = buffer + taken + delivered
    return len(seen) == len(set(seen))
