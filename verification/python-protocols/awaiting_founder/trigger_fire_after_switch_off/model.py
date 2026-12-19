# A batched trigger's deferred drain job and the user switching the workflow off.
# Mirrors apps/api/app/workers/tasks/workflow_tasks.py and services/workflow/service.py:
#   buffer_batch_event (batching.py:150)  -> RPUSH + a deferred ARQ job (window: minutes to a day)
#   deactivate_workflow (service.py:898)  -> unregister Composio triggers, activated = False; the job and the
#                                            buffer are untouched (ARQ cannot cancel; the comment relies on a claim gate)
#   _admit_fire (:1374)                   -> the claim that checks `activated` runs only for schedule fires
#   _execute_workflow_fire (:2045)        -> drains and runs the agent for an integration fire without checking it
# Rule: a workflow that is switched off never starts an agent run from a trigger.
activated = True
job_queued = False
ran_while_off = False


def event() -> None:
    global job_queued
    if job_queued:
        return
    job_queued = True


def switch_off() -> None:
    global activated
    activated = False


def job_fires() -> None:
    global job_queued, ran_while_off
    if not job_queued:
        return
    job_queued = False
    if not activated:
        ran_while_off = True  # no gate on `activated` for an integration fire


def never_runs_while_off() -> bool:
    return not ran_while_off
