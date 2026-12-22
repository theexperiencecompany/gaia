"""One scheduled fire per occurrence: a workflow's armed occurrence runs at most once, whoever enqueued it.

Rules: (1) an occurrence's agent run happens at most once, though two jobs for it fire (the arm
and a recovery scan's re-enqueue, or ARQ re-running a job) and a reaper may reset the row;
(2) a fire is refused as "already claimed" only after some fire's claim of the occurrence
committed, so a refusal never drops an occurrence nobody took.

Why: a double run double-delivers a briefing or digest and bills the agent run twice.

Code, one Postgres statement per step (each its own transaction, as no caller opens a unit):
  claim       workflow_tasks.py:1361 _claim_scheduled_fire -> workflows.py:819 claim_for_execution
              UPDATE workflows SET status='executing' WHERE id AND activated AND
              status='scheduled' AND trigger_next_run in [T1, T1+1s)  RETURNING
              READ COMMITTED: a row whose committed version does not match is skipped at once; a
              matching row another transaction holds is waited for, then its new version is
              locked and re-checked (EvalPlanQual): a failed re-check keeps that lock to COMMIT
  run         the agent run (a stand-in that counts runs)
  rearm       workflow_tasks.py:434 _rearm_if_scheduled -> scheduler_service.py:336
              UPDATE workflows SET status='scheduled', trigger_next_run=T2 WHERE id (set_status);
              update_task_status swallows a failure (workflow/scheduler.py:229) and the fire
              still arms T2's job (stubbed: ARQ)
  reap        scheduler_service.py:288 _reap: the reaper found the row EXECUTING past its 1h
              threshold (after every fire of T1 ended: a job dies at 30 min) and resets it to T2
  commit      unit_of_work.py:137; rollback unit_of_work.py:129 when the statement raised
A fault (at most one, as tla-py's --max-faults default) drops the connection before a statement or
loses the reply after it ran; a crash is the worker dying where the actor is.
"""

from typing import Literal

Fire = Literal["f1", "f2"]
Actor = Literal["f1", "f2", "reaper"]
Fault = Literal["none", "before", "after"]

status = "scheduled"  # committed run-state: scheduled | executing
next_run = "T1"  # committed trigger_next_run: T1 (the fires' occurrence) | T2 (the next one)
holder = ""  # the actor whose open transaction holds the row's lock
pending_status = ""  # the holder's uncommitted write
pending_next = ""
claimed = False  # some fire's claim of T1 committed
runs = 0
faults_left = 1

# phase: idle, claim | rearm | reap (parked on that UPDATE), waiting (blocked in it), commit,
# rollback, run, done, crashed; kind names the UPDATE an actor is in from send to commit.
phase: dict[str, str] = {"f1": "idle", "f2": "idle", "reaper": "idle"}
kind: dict[str, str] = {"f1": "", "f2": "", "reaper": ""}
answer: dict[str, str] = {"f1": "", "f2": "", "reaper": ""}


def _spend(fault: str) -> bool:
    """Spend the fault budget on fault; False when none is left."""
    global faults_left
    if fault == "none":
        return True
    if faults_left == 0:
        return False
    faults_left -= 1
    return True


def _claimable() -> bool:
    return status == "scheduled" and next_run == "T1"


def _lock(actor: str) -> None:
    """Take the row lock and stage actor's write: the claim, the re-arm or the reaper's reset."""
    global holder, pending_status, pending_next
    holder = actor
    if kind[actor] == "claim":
        pending_status = "executing"
        pending_next = "T1"
    else:
        pending_status = "scheduled"
        pending_next = "T2"
    phase[actor] = "commit"


def _release(committed: bool) -> None:
    """End the holder's transaction, then let the one waiting statement re-check the row.

    A waiting claim locks the row's new version before re-checking it, and keeps that lock
    though the re-check fails (Postgres's EvalPlanQual), so it holds the row, writing nothing,
    until its own transaction ends.
    """
    global holder, status, next_run, claimed, pending_status, pending_next
    if committed and pending_status != "":
        status = pending_status
        next_run = pending_next
        if pending_status == "executing":
            claimed = True
    holder = ""
    for waiter in ("f1", "f2", "reaper"):
        if phase[waiter] == "waiting" and holder == "":
            _lock(waiter)
            if kind[waiter] == "claim" and not _claimable():
                pending_status = ""
                pending_next = ""


def start(actor: Actor) -> None:
    if phase[actor] != "idle":
        return
    if actor != "reaper":
        kind[actor] = "claim"
        phase[actor] = "claim"
        return
    # The reaper takes a row EXECUTING for over an hour; a fire's job is killed at 30 minutes
    # (WORKER_JOB_TIMEOUT_SECONDS), so by then no fire of the occurrence is still live.
    if status == "executing" and _no_live_fire():
        kind[actor] = "reap"
        phase[actor] = "reap"


def _no_live_fire() -> bool:
    ended = ("idle", "done", "crashed")
    return phase["f1"] in ended and phase["f2"] in ended


def _update(actor: str, fault: str) -> None:
    """Send actor's UPDATE: skipped, waited on, or applied under the row lock.

    A failed UPDATE answers now what its rollback will: a fire's claim fails the job, while a
    re-arm's or reset's failure is swallowed (update_task_status) and the actor ends normally.
    """
    if fault == "after" and holder != "" and holder != actor:
        return
    spent = _spend(fault)
    if not spent:
        return
    if fault != "none":
        if kind[actor] == "claim":
            answer[actor] = "failed"
        elif kind[actor] == "rearm":
            answer[actor] = "ran"
        else:
            answer[actor] = "reaped"
    if fault == "before":
        phase[actor] = "rollback"
        return
    if kind[actor] == "claim" and not _claimable():
        phase[actor] = "rollback" if fault == "after" else "commit"
        return
    if holder != "":
        phase[actor] = "waiting"
        return
    _lock(actor)
    if fault == "after":
        phase[actor] = "rollback"


def claim(fire: Fire, fault: Fault) -> None:
    if phase[fire] == "claim":
        _update(fire, fault)


def rearm(fire: Fire, fault: Fault) -> None:
    if phase[fire] == "rearm":
        _update(fire, fault)


def reap(fault: Fault) -> None:
    if phase["reaper"] == "reap":
        _update("reaper", fault)


def run(fire: Fire) -> None:
    global runs
    if phase[fire] != "run":
        return
    runs += 1
    kind[fire] = "rearm"
    phase[fire] = "rearm"


def commit(actor: Actor, fault: Fault) -> None:
    if phase[actor] != "commit":
        return
    spent = _spend(fault)
    if not spent:
        return
    phase[actor] = "done"
    wrote = holder == actor and pending_status != ""
    if holder == actor:
        _release(fault != "before")
    if not wrote:
        # A claim the row did not match: its transaction wrote nothing.
        answer[actor] = "refused" if fault == "none" else "failed"
    elif kind[actor] == "rearm":
        answer[actor] = "ran"
    elif kind[actor] == "reap":
        answer[actor] = "reaped"
    elif fault == "none":
        phase[actor] = "run"
    else:
        answer[actor] = "failed"


def rollback(actor: Actor) -> None:
    if phase[actor] != "rollback":
        return
    phase[actor] = "done"
    if holder == actor:
        _release(False)


def crash(actor: Actor) -> None:
    if phase[actor] in ("idle", "done", "crashed"):
        return
    spent = _spend("crash")
    if not spent:
        return
    phase[actor] = "crashed"
    if holder == actor:
        _release(False)


def one_run_per_occurrence() -> bool:
    return runs <= 1


def refused_only_after_a_claim() -> bool:
    refused = answer["f1"] == "refused" or answer["f2"] == "refused"
    return not refused or claimed
