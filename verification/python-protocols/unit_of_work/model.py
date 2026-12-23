"""A unit of work: one transaction its body and the steps it runs in parallel write through.

Rules: (1) a unit that reports success saved every write made in it; (2) one that raised saved
none, whatever its other steps go on to do; (3) an after-commit effect runs only for saved writes.

Why: Postgres answers COMMIT after a failed statement with a silent rollback, so a body that caught
the failure reported success, queued its follow-ups and lost the data. A step still running when
another failed opened a transaction of its own and saved its half of what was undone.

Code, one atomic step each (apps/api/app/db/unit_of_work.py):
  body_write  UnitOfWork.execute from the body; "caught" is a failed statement the body swallows
  step_write  UnitOfWork.execute from a parallel step, or unit_of_work's wrapper once the unit ended
  step_fails  a parallel step raises, so the body does: _open_unit's rollback
  body_ends   the body returns: _commit, which rolls back and raises after a failed statement
Not modelled: conflict retries (a retry is a new unit), discard() (a rollback with no error), the
process dying (its steps die with it, and Postgres rolls the open transaction back), and two
statements at once (the unit's lock serializes them; the contract tests cover both ends).
"""

from typing import Literal

Unit = Literal["open", "saved", "undone"]

unit: Unit = "open"
aborted = False
written: list[str] = []
saved: list[str] = []
step_writes = 0
step_used_unit = False
step_refused = False
effects = 0


def body_write(outcome: Literal["ok", "caught"]) -> None:
    global written, aborted
    if unit != "open" or aborted or "body" in written:
        return
    if outcome == "caught":
        aborted = True
    else:
        written = written + ["body"]


def step_write() -> None:
    global written, saved, step_writes, step_used_unit, step_refused
    if step_writes >= 2 or step_refused or aborted:
        return
    if unit == "open":
        written = written + ["step"]
        step_used_unit = True
    elif unit == "undone" and step_used_unit:
        step_refused = True
        return
    else:
        saved = saved + ["later"]
    step_writes += 1


def step_fails() -> None:
    global unit
    if unit == "open":
        unit = "undone"


def body_ends() -> None:
    global unit, saved, effects
    if unit != "open":
        return
    if aborted:
        unit = "undone"
        return
    unit = "saved"
    saved = saved + written
    effects += 1


def success_saved_every_write() -> bool:
    return unit != "saved" or all(write in saved for write in written)


def an_undone_unit_saved_nothing() -> bool:
    return unit != "undone" or not step_used_unit or not saved


def an_effect_only_for_saved_writes() -> bool:
    return effects == 0 or unit == "saved"
