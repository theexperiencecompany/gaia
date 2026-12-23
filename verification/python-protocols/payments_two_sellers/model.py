"""A user can pay GAIA through two sellers at once: automation runs exactly while either is paid.

Rules: (1) once every change has been worked off, the user's workflows are on when at least one
subscription is active; (2) and off when none is.

Why: someone who bought on the web and again in the app is still a customer when one of the two
lapses. Pausing them for it silently stops everything they pay for; not pausing the last lapse
gives the product away.

Code: a seller's report commits its subscription row with the effect it owes (subscription_events.py
apply_subscription_event, one unit of work); the drain runs the effects of one user in the order
they were written (outbox.py claim_due, one drainer per claim):
  report       its statements up to outbox_repository.add's lock on the user's moves: with the
               lock it writes its outbox row, whose place is now fixed, and stops at COMMIT;
               without it, it waits
  commit       COMMIT: the subscription's status and the owed effect become visible together, and
               a waiting report writes its row
  claim        claim_due: an effect waits while an earlier one it can see is unfinished
  look         deactivate_workflows_for_lapsed_subscription: does any subscription still pay?
  switch_off   lapsable_workflows, then WorkflowService.deactivate_workflow for each
  switch_on    reactivate_workflows_for_restored_subscription: the same, for those a lapse switched off
  settle       outbox_repository.complete
A crash is a process dying where it is: a report's transaction rolls back, and a drainer's effect is
claimed again once its lease ends. Reports are numbered as they are written. Not modelled: reports of one subscription arriving out of order
(payments_subscription_order), a report dying while it waits (it has written nothing), and an effect given up on after its last attempt.
"""

from typing import Literal

Seller = Literal["dodo", "apple"]
Change = Literal[1, 2, 3]

seeded = False
paying: dict[str, bool] = {"dodo": False, "apple": False}
workflow = "on"
written = 0
crashes_left = 1

seller: dict[int, str] = {1: "", 2: "", 3: ""}
effect: dict[int, str] = {1: "", 2: "", 3: ""}  # pause | resume
phase: dict[int, str] = {1: "none", 2: "none", 3: "none"}
waiting = ""  # the seller whose report waits for the other's to commit


def _paid() -> bool:
    return paying["dodo"] or paying["apple"]


def seed(both: bool) -> None:
    """Start paid through both sellers or through Apple alone, which Dodo alone mirrors."""
    global seeded
    if seeded:
        return
    seeded = True
    paying["dodo"] = both
    paying["apple"] = True


def _committing() -> bool:
    return phase[1] == "written" or phase[2] == "written" or phase[3] == "written"


def _write(by: str) -> None:
    global written
    written += 1
    seller[written] = by
    effect[written] = "pause" if paying[by] else "resume"
    phase[written] = "written"


def _hand_over() -> None:
    """End the holder's transaction: the report waiting on its lock runs on."""
    global waiting
    if waiting != "":
        _write(waiting)
        waiting = ""


def report(by: Seller) -> None:
    global waiting
    if not seeded or written == 3 or (written == 2 and waiting != "") or waiting == by:
        return
    for earlier in (1, 2, 3):
        if phase[earlier] == "written" and seller[earlier] == by:
            return
    if _committing():
        waiting = by
        return
    _write(by)


def commit(change: Change) -> None:
    if phase[change] != "written":
        return
    phase[change] = "owed"
    paying[seller[change]] = effect[change] == "resume"
    _hand_over()


def claim(change: Change) -> None:
    if phase[change] != "owed":
        return
    # An uncommitted row is invisible to the claim, so it holds nobody back.
    for earlier in (1, 2, 3):
        if earlier < change and phase[earlier] not in ("written", "done", "lost"):
            return
    phase[change] = "look" if effect[change] == "pause" else "switch_on"


def look(change: Change) -> None:
    if phase[change] != "look":
        return
    phase[change] = "settle" if _paid() else "switch_off"


def switch_off(change: Change) -> None:
    global workflow
    if phase[change] != "switch_off":
        return
    workflow = "off"
    phase[change] = "settle"


def switch_on(change: Change) -> None:
    global workflow
    if phase[change] != "switch_on":
        return
    workflow = "on"
    phase[change] = "settle"


def settle(change: Change) -> None:
    if phase[change] != "settle":
        return
    phase[change] = "done"


def crash(change: Change) -> None:
    global crashes_left
    if phase[change] in ("none", "owed", "done", "lost") or crashes_left == 0:
        return
    crashes_left -= 1
    if phase[change] == "written":
        phase[change] = "lost"
        _hand_over()
    else:
        phase[change] = "owed"


def _worked_off() -> bool:
    return (
        seeded
        and phase[1] in ("none", "done", "lost")
        and phase[2] in ("none", "done", "lost")
        and phase[3] in ("none", "done", "lost")
    )


def whoever_pays_keeps_their_automation() -> bool:
    return not _worked_off() or not _paid() or workflow == "on"


def nobody_who_stopped_paying_keeps_it() -> bool:
    return not _worked_off() or _paid() or workflow == "off"
