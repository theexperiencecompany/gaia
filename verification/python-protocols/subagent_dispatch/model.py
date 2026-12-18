"""Background subagent dispatch: a delegating tool call starts its subagent at most once.

Rules: (1) one tool call starts at most one background run, however often its node replays;
(2) a dispatch refused because the subagent's thread was busy leaves the call free to dispatch
again: once every attempt ended, none was stopped and no run started, nobody holds the claim;
(3) an attempt acknowledges "dispatched" only when a run for the call started.

Why: a delegation sharing its node with a pause re-runs when the pause resumes (same tool call
id from the checkpoint); a second run does the subagent's work twice, a lost one never reports.

Code (apps/api/app/agents/), one atomic step per await, delegation.py:172 _dispatch_background:
  start       attempt k of the node, after attempt k-1 ended; busy: another run holds the thread
  dispatch    core/background/bg_results.py:24 SET dispatch NX EX; lost -> acknowledge, no run
  thread      core/background/running_registry.py:47 SET thread NX EX; lost -> release, refuse
  release     bg_results.py:29 DEL dispatch
  record      running_registry.py:53 HSET the conversation's running map
  expire      running_registry.py:54 EXPIRE it
  stop_check  core/background/run_stop.py:30 EXISTS stop flag; clear -> start the run (:194)
  dereg_map   running_registry.py:62 HDEL     (stopped before start)
  dereg_key   running_registry.py:63 DEL thread
  frees       the other run on the thread ending (its own deregister)
  run_ends    the started run ending, deregistering its thread (delegation.py:241 _run_background)
Stops are modelled only on the last attempt: whether a node replays after its stream was
stopped is an open question (a replay there would acknowledge a run that never started).
"""

from typing import Literal

Attempt = Literal["a1", "a2"]

dispatch_claim = False
thread_holder = ""  # "" | other | a1 | a2
started = 0

phase: dict[str, str] = {"a1": "idle", "a2": "idle"}
stop: dict[str, bool] = {"a1": False, "a2": False}
answer: dict[str, str] = {"a1": "", "a2": ""}


def start(attempt: Attempt, busy: bool, stopped: bool) -> None:
    global thread_holder
    if phase[attempt] != "idle":
        return
    if attempt == "a2" and phase["a1"] != "done":
        return
    if stopped and attempt == "a1":
        return
    if busy:
        if thread_holder != "":
            return
        thread_holder = "other"
    stop[attempt] = stopped
    phase[attempt] = "dispatch"


def dispatch(attempt: Attempt) -> None:
    global dispatch_claim
    if phase[attempt] != "dispatch":
        return
    if dispatch_claim:
        answer[attempt] = "ack"
        phase[attempt] = "done"
        return
    dispatch_claim = True
    phase[attempt] = "thread"


def thread(attempt: Attempt) -> None:
    global thread_holder
    if phase[attempt] != "thread":
        return
    if thread_holder != "":
        phase[attempt] = "release"
        return
    thread_holder = attempt
    phase[attempt] = "record"


def release(attempt: Attempt) -> None:
    global dispatch_claim
    if phase[attempt] != "release":
        return
    dispatch_claim = False
    answer[attempt] = "busy"
    phase[attempt] = "done"


def record(attempt: Attempt) -> None:
    if phase[attempt] != "record":
        return
    phase[attempt] = "expire"


def expire(attempt: Attempt) -> None:
    if phase[attempt] != "expire":
        return
    phase[attempt] = "stop_check"


def stop_check(attempt: Attempt) -> None:
    global started
    if phase[attempt] != "stop_check":
        return
    if stop[attempt]:
        phase[attempt] = "dereg_map"
        return
    started += 1
    answer[attempt] = "ack"
    phase[attempt] = "done"


def dereg_map(attempt: Attempt) -> None:
    if phase[attempt] != "dereg_map":
        return
    phase[attempt] = "dereg_key"


def dereg_key(attempt: Attempt) -> None:
    global thread_holder
    if phase[attempt] != "dereg_key":
        return
    thread_holder = ""
    answer[attempt] = "stopped"
    phase[attempt] = "done"


def frees() -> None:
    global thread_holder
    if thread_holder != "other":
        return
    thread_holder = ""


def run_ends() -> None:
    global thread_holder
    if thread_holder not in ("a1", "a2") or started == 0:
        return
    thread_holder = ""


def starts_at_most_once() -> bool:
    return started <= 1


def a_busy_refusal_frees_the_call() -> bool:
    ended = phase["a1"] in ("idle", "done") and phase["a2"] in ("idle", "done")
    refused = answer["a1"] == "busy" or answer["a2"] == "busy"
    stopped = answer["a1"] == "stopped" or answer["a2"] == "stopped"
    return not (ended and refused and not stopped and started == 0) or not dispatch_claim


def acknowledges_only_a_started_run() -> bool:
    acked = answer["a1"] == "ack" or answer["a2"] == "ack"
    return not acked or started >= 1
