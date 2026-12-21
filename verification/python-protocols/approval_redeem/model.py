"""An approved action starts at most once, only on a yes, and records its end once.

Rules: (1) however many redeems race for one approval, its action starts at most once; (2) only a
logged yes starts it: a denied, cancelled (Stop) or undecided approval never does, and a redeem
that checks after a Stop was logged is refused; (3) an action's end is recorded once: a redeem
that finishes after the stalled-action reconciler already ended the row loses, it does not
overwrite.

Why: one approval must send one email; a late tap on a stopped card must run nothing; a tool that
outlives the reconciler's cutoff must not rewrite what the card already says.

Code (apps/api/app/services/hil/ledger_decide.py), one atomic step per await:
  decide    the decision taking its place in the log and the row (the approval_handoff area proves
            its steps; here one step: the first of yes, no and Stop stands)
  check     :476 _redeem_refusal on the logged decision, :433 _stopped_refusal (reads the Stop)
  claim     db/repositories/approval_ledger.py:161 claim_executing: CAS approved and not started
  dispatch  :521 dispatch_tool: the tool acts; a raise is reconciled as unknown (:525)
  finish    approval_ledger.py:152 finish_action: CAS executing -> result, only the first wins;
            a tool that raised restates the card whatever the CAS said (:528)
  settle    :582 _settle_terminal: the log restates the card with the result
  reconcile :779 reconcile_conversation_ledger: finish_action unknown on an executing claim older
            than STALLED_EXECUTING_MINUTES (time passing is not a step: any claim may be that old)
  crash     a process dying between any two steps
"""

from typing import Literal

Decider = Literal["d1", "d2"]
Redeemer = Literal["r1", "r2"]
Tool = Literal["acts", "raises"]

log_decision = ""  # "" | approve | cancel
row_outcome = ""  # "" | approve | cancel
action = ""  # "" | executing | executed | unknown
dispatches = 0
finishes = 0
stopped = False

phase: dict[str, str] = {"r1": "idle", "r2": "idle", "z": "idle"}
tool: dict[str, str] = {"r1": "", "r2": ""}
late: dict[str, bool] = {"r1": False, "r2": False}
dispatched: dict[str, bool] = {"r1": False, "r2": False}


def decide(who: Decider) -> None:
    global log_decision, row_outcome
    if log_decision != "":
        return
    log_decision = "approve" if who == "d1" else "cancel"
    row_outcome = log_decision


def stop() -> None:
    global stopped
    stopped = True


def redeem(who: Redeemer, what: Tool) -> None:
    if phase[who] != "idle" or (who == "r2" and what == "raises"):
        return
    tool[who] = what
    phase[who] = "check"


def check(who: Redeemer) -> None:
    if phase[who] != "check":
        return
    if log_decision != "approve":
        phase[who] = "done"
        return
    late[who] = stopped
    phase[who] = "done" if stopped else "claim"


def claim(who: Redeemer) -> None:
    global action
    if phase[who] != "claim":
        return
    if row_outcome == "approve" and action == "":
        action = "executing"
        phase[who] = "dispatch"
        return
    phase[who] = "done"


def dispatch(who: Redeemer) -> None:
    global dispatches
    if phase[who] != "dispatch":
        return
    dispatches += 1
    dispatched[who] = True
    phase[who] = "finish"


def finish(who: Redeemer) -> None:
    global action, finishes
    if phase[who] != "finish":
        return
    if action == "executing":
        action = "executed" if tool[who] == "acts" else "unknown"
        finishes += 1
        phase[who] = "settle"
        return
    phase[who] = "settle" if tool[who] == "raises" else "done"


def settle(who: Redeemer) -> None:
    if phase[who] != "settle":
        return
    phase[who] = "done"


def reconcile() -> None:
    if phase["z"] != "idle" or action != "executing":
        return
    phase["z"] = "finish"


def reconciler_finish() -> None:
    global action, finishes
    if phase["z"] != "finish":
        return
    if action == "executing":
        action = "unknown"
        finishes += 1
        phase["z"] = "settle"
        return
    phase["z"] = "done"


def reconciler_settle() -> None:
    if phase["z"] != "settle":
        return
    phase["z"] = "done"


def crash(who: Redeemer) -> None:
    if phase[who] in ("idle", "done", "crashed"):
        return
    phase[who] = "crashed"


def the_action_starts_at_most_once() -> bool:
    return dispatches <= 1


def only_a_logged_yes_starts_it() -> bool:
    return dispatches == 0 or log_decision == "approve"


def its_end_is_recorded_once() -> bool:
    return finishes <= 1


def a_check_after_a_stop_refuses() -> bool:
    return not any(dispatched[r] and late[r] for r in ("r1", "r2"))
