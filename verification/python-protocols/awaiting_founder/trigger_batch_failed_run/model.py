# A batched integration trigger: events buffer in Redis, one deferred job drains them and runs the workflow.
# Mirrors apps/api/app/workers/tasks/workflow_tasks.py _execute_workflow_fire and services/triggers/batching.py:
#   buffer_batch_event (:150)  -> RPUSH the event
#   drain_trigger_batch (:249) -> LRANGE + DEL in one transaction, called after every gate (workflow_tasks.py:2125)
#   _run_and_record_success    -> the run; an exception is re-raised (_record_run_failure) and ARQ does not retry it
#   _reschedule_refill_safe    -> only re-arms a drain when events landed AFTER the drain
# Rule: an event the user's trigger delivered is not lost because the run it was drained for failed.

buffered = 0
inflight = 0
delivered = 0
lost = 0


def event() -> None:
    global buffered
    if buffered + inflight + delivered + lost >= 2:
        return
    buffered += 1


def drain() -> None:
    global buffered, inflight
    if buffered == 0 or inflight > 0:
        return
    inflight, buffered = buffered, 0


def run(ok: bool) -> None:
    global inflight, delivered, lost
    if inflight == 0:
        return
    if ok:
        delivered += inflight
    else:
        lost += inflight  # the key is already deleted; no job is armed for these events
    inflight = 0


def no_event_lost() -> bool:
    return lost == 0
