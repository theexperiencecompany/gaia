"""Work handed to a busy executor lands inside its run, is lost by no death, and is carried at the end.

Rules: (1) work delivered while a run holds the conversation never starts a second run: at most
one run holds the busy lock; (2) an inbox entry leaves the inbox only once it is committed in the
thread, and is committed at most once; (3) while no run has died, an entry that landed after a
run's last model call is carried into a new run: once nobody is working, none waits uncommitted;
(4) an approval's decision is read as that decision and a subagent's result as that result,
whoever holds the conversation when it lands, never as the user asking for something new.

Why: two parallel executors on one conversation do a task twice; a subagent result in the gap
between a run's last model call and its end would otherwise be dropped; a decision read as a new
request makes the finish gate refuse the run's honest report of it, since no work follows it.

Code (apps/api/app/agents/core/background/), one atomic step per Redis command or node commit:
  offer      executor_runner.py deliver_to_executor, an approval's decision: _start_executor_run
             (SET NX the busy lock); won -> a run starts with the decision as its task
  append     executor_runner.py leave_for_executor, a subagent's result, or a decision whose offer
             lost: executor_channel.py:101 RPUSH the entry
  wake       executor_runner.py wake_executor_for_inbox -> _start_executor_run ->
             executor_queue.py:140 claim_conversation: SET NX the busy lock; won -> a run starts
  drain      executor_channel.py:332 apply_drain: LRANGE the inbox; an entry the thread already
             holds is retired (LREM), the others are staged
  commit     the model node commits the staged entries to the thread (no Redis)
  release    executor_runner.py:669 _release_executor_lock: DEL the lock the run still owns
  read       :952 _carry_pending_into_new_run: LRANGE the inbox, read the thread, LREM entries it
             holds (the retire is the model's `retire`)
  carry      :924 _start_executor_run: SET NX the lock; won -> a carry run starts
  crash      a run dying between any two steps; its lock stays
Not modelled: a plain no, which only appends (a live run is told, none is started for it).
One piece of work. A run drains before every model call, so one that starts has drained before it ends
(the first run was already mid-way); a run that finishes its last model call enters release.
"""

from typing import Literal

Run = Literal["r1", "r2", "r3"]

lock = "r1"  # "" | the run holding the busy lock
inbox = "absent"  # absent | pending | retired
committed = 0  # times the entry is in the thread
crashed_any = False
work = ""  # "" | result | decision: what was delivered
read_as = ""  # "" | result | decision | request: how the run that gets it is told it

phase: dict[str, str] = {"r1": "running", "r2": "idle", "r3": "idle"}
drained: dict[str, bool] = {"r1": True, "r2": False, "r3": False}
staged: dict[str, bool] = {"r1": False, "r2": False, "r3": False}
pending: dict[str, bool] = {"r1": False, "r2": False, "r3": False}
deliverer = "idle"


def offer() -> None:
    global lock, deliverer, work, read_as
    if deliverer != "idle":
        return
    work = "decision"
    if lock == "":
        lock = "r2"
        phase["r2"] = "running"
        read_as = "decision"
        deliverer = "done"
    else:
        deliverer = "append"


def append() -> None:
    global inbox, deliverer, work, read_as
    if deliverer == "idle":
        work = "result"
    elif deliverer != "append":
        return
    inbox = "pending"
    read_as = work
    deliverer = "wake"


def wake() -> None:
    global lock, deliverer
    if deliverer != "wake":
        return
    deliverer = "done"
    if lock == "":
        if phase["r2"] == "idle":
            lock = "r2"
            phase["r2"] = "running"
        elif phase["r3"] == "idle":
            lock = "r3"
            phase["r3"] = "running"


def drain(who: Run) -> None:
    global inbox
    if phase[who] != "running":
        return
    drained[who] = True
    if inbox == "pending":
        if committed > 0:
            inbox = "retired"
        else:
            staged[who] = True
            phase[who] = "staged"


def commit(who: Run) -> None:
    global committed
    if phase[who] != "staged":
        return
    committed += 1
    staged[who] = False
    phase[who] = "running"


def finish_run(who: Run) -> None:
    if phase[who] != "running" or not drained[who]:
        return
    phase[who] = "release"


def release(who: Run) -> None:
    global lock
    if phase[who] != "release":
        return
    if lock == who:
        lock = ""
    phase[who] = "read"


def read(who: Run) -> None:
    if phase[who] != "read":
        return
    if inbox == "pending" and committed > 0:
        phase[who] = "retire"
    elif inbox == "pending":
        pending[who] = True
        phase[who] = "carry"
    else:
        phase[who] = "done"


def retire(who: Run) -> None:
    global inbox
    if phase[who] != "retire":
        return
    inbox = "retired"
    phase[who] = "done"


def carry(who: Run) -> None:
    global lock
    if phase[who] != "carry":
        return
    if lock == "":
        if phase["r2"] == "idle":
            lock = "r2"
            phase["r2"] = "running"
        elif phase["r3"] == "idle":
            lock = "r3"
            phase["r3"] = "running"
    phase[who] = "done"


def crash(who: Run) -> None:
    global crashed_any
    if phase[who] in ("idle", "done", "crashed"):
        return
    phase[who] = "crashed"
    crashed_any = True


def _working() -> bool:
    return deliverer in ("idle", "append", "wake") or any(
        p not in ("idle", "done", "crashed") for p in phase.values()
    )


def at_most_one_run_holds_the_conversation() -> bool:
    return sum(1 for p in phase.values() if p in ("running", "staged")) <= 1


def the_entry_is_committed_at_most_once() -> bool:
    return committed <= 1


def the_inbox_loses_nothing_uncommitted() -> bool:
    return inbox != "retired" or committed >= 1


def a_late_entry_is_never_left_behind() -> bool:
    left = inbox == "pending" and committed == 0 and not _working() and not crashed_any
    return not left


def delivered_work_is_read_as_what_it_is() -> bool:
    return read_as in ("", work)
