"""The retention purge deletes every expiring table's old rows, and a table whose purge fails does not stop the rest.

Rules: (1) once the purge has ended, every rule was attempted (a failed rule costs only its own
table's purge this hour); (2) a rule counts as purged only after its transaction committed.
Rule 1 fails: see repro.py in this folder.
Why: one table that cannot be purged (a lock timeout, a dropped connection, a bad row) must not let
the other eleven grow without bound until it is fixed; the rows are personal data with a promised life.

Code, one Postgres statement per step (apps/api/app/db/retention.py purge_expired :78, its loop :85-87; _purge :92):
  start     purge_expired begins with RETENTIONS[0]
  delete    :98 DELETE FROM <table> WHERE <column> < now - keep_for [AND only]  (one unit of work per rule)
  commit    unit_of_work.py:137 COMMIT; then the loop goes on to the next rule (:85)
  rollback  unit_of_work.py:129 ROLLBACK when the delete raised; the exception leaves purge_expired
            (no try/except in the loop), so no later rule runs
A fault (at most one) drops the connection before a statement or loses the reply after it ran.
"""

from typing import Literal

Fault = Literal["none", "before", "after"]

RULES = 12

at = 0  # the rule in progress (0-based, RETENTIONS order)
stage = "idle"  # idle | delete | commit | rollback | done
attempted = 0  # rules whose delete was sent
committed = 0  # rules whose transaction committed
raised = False
faults_left = 1


def _spend(fault: str) -> bool:
    """Spend the fault budget on fault; False when none is left."""
    global faults_left
    if fault == "none":
        return True
    if faults_left == 0:
        return False
    faults_left -= 1
    return True


def start() -> None:
    global stage
    if stage != "idle":
        return
    stage = "delete"


def delete(fault: Fault) -> None:
    global stage, attempted
    if stage != "delete":
        return
    spent = _spend(fault)
    if not spent:
        return
    attempted += 1
    stage = "rollback" if fault != "none" else "commit"


def commit(fault: Fault) -> None:
    global stage, at, committed, raised
    if stage != "commit":
        return
    spent = _spend(fault)
    if not spent:
        return
    if fault != "none":
        raised = True
        stage = "done"
        return
    committed += 1
    at += 1
    stage = "done" if at == RULES else "delete"


def rollback() -> None:
    global stage, raised
    if stage != "rollback":
        return
    raised = True
    stage = "done"


def purged_only_after_commit() -> bool:
    return committed <= attempted


def every_rule_attempted_once_the_purge_ends() -> bool:
    return stage != "done" or attempted == RULES
