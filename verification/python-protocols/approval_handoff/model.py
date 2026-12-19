"""An approval decision is carried out: a tap or the sweep hands it to its waiting work, lease-guarded.

Rules: (1) one decision stands per approval, and the ledger row never holds another one; (2) the
hand-off to the waiting work runs once, unless a lapsed lease was taken over; (3) a decision the
log holds is never orphaned: while it is not handed off and nobody is working on it, a lease
still marks it, so the sweep finds it once the lease lapses (a tap that died, or failed, between
its steps loses nothing).

Why: a tap that dies after the log took "approved" must still start the action, and a tap and
the sweep that both carry it out must not both wake the work.

Code (apps/api/app/), one atomic step per await, services/hil/ledger_decide.py:
  start     :170 _decide: a tap (approve or deny), or sweeper.py:92 hand_off_stale_decision
  claim     db/repositories/approval_ledger.py:86 claim_delivery: lease the hand-off while the row
            is pending with no lease, or the lease lapsed
  record    services/conversation/work_log.py:161 record_approval_decided: the log's first
            decision stands, every later one reads it back (the sweep reads it, :193)
  settle    ledger_decide.py:304 the row takes the logged outcome (approval_ledger.py:126); a holder
            whose claim saw the row pending, and finds it settled meanwhile (a takeover got there
            first), raises LedgerDriftError: it ends like a crash
  handoff   ledger_decide.py:318 _hand_off: wake the waiting work (a ticket, a verdict, a resume)
  finish    approval_ledger.py:103 finish_delivery: clear the lease this hand-off began
  crash     a process dying (or an error escaping) between any two steps: the lease stays
  lapse     time passing: the lease of a holder that died can be taken over after
            DECISION_HANDOFF_LEASE. Not modelled: a holder that stalls past the lease and lives
            (it carries on beside the sweep: two hand-offs, and a decision it logs after the
            sweep cleared an empty lease is orphaned if it then dies). Not while
            an actor sits between reading its clock and its claim: it would still see the old time
A tap that lost the claim records its decision (first wins) right after (one step here: the sweep
cannot lapse a lease inside the milliseconds between them) and ends; the lease holder carries
out whatever the log holds. The sweep's claim and log read are one transaction (sweeper.py:94).
"""

from typing import Literal

Tap = Literal["t1", "t2"]
Sweep = Literal["s1"]
Actor = Literal["t1", "t2", "s1"]

log_decision = ""  # "" | approve | deny
row_outcome = ""  # "" | approve | deny
lease = ""  # "" | the actor holding the hand-off lease
lapsed = False
handoffs = 0
took_over = False

phase: dict[str, str] = {"t1": "idle", "t2": "idle", "s1": "idle"}
wants: dict[str, str] = {"t1": "", "t2": "", "s1": ""}
stands: dict[str, str] = {"t1": "", "t2": "", "s1": ""}
snap: dict[str, str] = {"t1": "", "t2": "", "s1": ""}


def tap(who: Tap) -> None:
    if phase[who] != "idle":
        return
    wants[who] = "approve" if who == "t1" else "deny"
    phase[who] = "claim"


def sweep(who: Sweep) -> None:
    if phase[who] != "idle" or lease == "" or not lapsed:
        return
    phase[who] = "claim"


def claim(who: Actor) -> None:
    global lease, lapsed, took_over, log_decision
    if phase[who] != "claim":
        return
    free = (row_outcome == "" and lease == "") or (lease != "" and lapsed)
    if free:
        if lapsed:
            took_over = True
        lease = who
        lapsed = False
        snap[who] = row_outcome
        phase[who] = "record" if who in ("t1", "t2") else "read"
        return
    if who in ("t1", "t2") and log_decision == "":
        log_decision = wants[who]
    phase[who] = "done"


def record(who: Actor) -> None:
    global log_decision
    if phase[who] == "record":
        if log_decision == "":
            log_decision = wants[who]
        stands[who] = log_decision
        phase[who] = "settle"


def read(who: Actor) -> None:
    global lease, lapsed
    if phase[who] != "read":
        return
    if log_decision == "":
        if lease == who:
            lease = ""
            lapsed = False
        phase[who] = "done"
        return
    stands[who] = log_decision
    phase[who] = "settle"


def settle(who: Actor) -> None:
    global row_outcome
    if phase[who] != "settle":
        return
    if snap[who] == "" and row_outcome != "":
        phase[who] = "crashed"
        return
    if snap[who] == "":
        row_outcome = stands[who]
    phase[who] = "handoff"


def handoff(who: Actor) -> None:
    global handoffs
    if phase[who] != "handoff":
        return
    handoffs += 1
    phase[who] = "finish"


def finish(who: Actor) -> None:
    global lease, lapsed
    if phase[who] != "finish":
        return
    if lease == who:
        lease = ""
        lapsed = False
    phase[who] = "done"


def crash(who: Actor) -> None:
    if phase[who] in ("idle", "done", "crashed"):
        return
    phase[who] = "crashed"


def lapse() -> None:
    global lapsed
    if lease == "" or phase[lease] != "crashed" or "claim" in phase.values():
        return
    lapsed = True


def _working() -> bool:
    return any(p not in ("idle", "done", "crashed") for p in phase.values())


def one_decision_stands() -> bool:
    return row_outcome in ("", log_decision)


def handoff_once_unless_taken_over() -> bool:
    return handoffs <= 1 or took_over


def a_logged_decision_is_never_orphaned() -> bool:
    orphaned = log_decision != "" and handoffs == 0 and not _working() and lease == ""
    return not orphaned
