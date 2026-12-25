"""Restore against erase: an account is either given back whole or erased, never both and never neither.

Rules: (1) a restore that answers ok means nothing of the account was ever erased, and the account
is there; (2) a restore is refused only when erasing has started; (3) two runs never erase one
account at once; (4) an account that is neither restored nor gone is still waiting, so a later run
finishes it, whatever failed or crashed.
Why: erasing cannot be undone. A person told "your account is back" while a run empties its stores
loses everything; one left half-erased and forgotten keeps personal data past the promised date.

Code (apps/api/app), one Postgres statement or transaction end per step:
  the restore, one unit   services/account_deletion/lifecycle.py restore_account
    r_lock      users.lock: SELECT ... FOR UPDATE; no row -> refused
    r_withdraw  account_deletions.withdraw: DELETE WHERE attempts = 0
    r_look      account_deletions.get: is it still waiting? -> refused
    r_commit / r_refuse
  a run on one account    services/account_deletion/job.py erase_due_accounts, _erase
    claim       account_deletions.claim_due: UPDATE attempts + 1, run_after = now + lease, of a due
                row found with FOR UPDATE SKIP LOCKED; then its own COMMIT
    erase       every outside store, no transaction open; it works, or a step fails after others ran
    lock, delete, commit    erase.py _replace_with_summary: users.lock, DELETE users (which
                cascades to the account_deletions row), COMMIT
    fail        account_deletions.record_failure: UPDATE WHERE attempts = the claimed one; COMMIT
  lapse       run_after passes: the lease of a dead run, or the wait after a failure
A run can crash at any step. Not modelled: a lease lapsing under a live run (ERASE_TIMEOUT is a
third of ERASE_LEASE), the summary's reads (they take no lock), a second restore, and asking again.
"""

from typing import Literal

Run = Literal["a", "b"]

row = "waiting"  # the committed account_deletions row: waiting | gone
attempts = 0
held = False  # run_after is in the future
user = "there"  # the committed users row: there | gone
outside = "kept"  # the stores that are not Postgres: kept | erased (never undone)

row_lock = ""  # the transaction holding the account_deletions row
user_lock = ""  # the transaction holding the users row
crashes_left = 1

restorer = "idle"
answer = ""  # "" | restored | refused
phase: dict[str, str] = {"a": "idle", "b": "idle"}


def _free_row() -> None:
    """Release the account_deletions row: whoever waits on it re-checks its WHERE and goes on."""
    global row_lock, restorer
    row_lock = ""
    if restorer == "wait_row":
        row_lock = "r"
        restorer = "commit" if attempts == 0 else "look"
    for run in ("a", "b"):
        if phase[run] == "wait_fail":
            row_lock = run
            phase[run] = "commit_fail"


def _free_user() -> None:
    """Release the users row: whoever waits on it goes on, unless it is gone."""
    global user_lock, restorer
    user_lock = ""
    if restorer == "wait_user":
        if user == "there":
            user_lock = "r"
            restorer = "withdraw"
        else:
            restorer = "refuse"
    for run in ("a", "b"):
        if phase[run] == "wait_user":
            user_lock = run
            phase[run] = "delete"


def ask_restore() -> None:
    global restorer
    if restorer != "idle":
        return
    restorer = "lock"


def r_lock() -> None:
    global restorer, user_lock
    if restorer != "lock":
        return
    if user_lock != "":
        restorer = "wait_user"
        return
    if user == "gone":
        restorer = "refuse"
        return
    user_lock = "r"
    restorer = "withdraw"


def r_withdraw() -> None:
    global restorer, row_lock
    if restorer != "withdraw":
        return
    if attempts != 0:
        restorer = "look"
        return
    if row_lock != "":
        restorer = "wait_row"
        return
    row_lock = "r"
    restorer = "commit"


def r_look() -> None:
    global restorer
    if restorer != "look":
        return
    restorer = "refuse"


def r_commit() -> None:
    global restorer, answer, row
    if restorer != "commit":
        return
    row = "gone"
    answer = "restored"
    restorer = "done"
    _free_row()
    _free_user()


def r_refuse() -> None:
    global restorer, answer
    if restorer != "refuse":
        return
    answer = "refused"
    restorer = "done"
    if row_lock == "r":
        _free_row()
    if user_lock == "r":
        _free_user()


def start(run: Run) -> None:
    if phase[run] != "idle":
        return
    phase[run] = "claim"


def claim(run: Run) -> None:
    global row_lock
    if phase[run] != "claim":
        return
    if row == "waiting" and not held and row_lock == "":
        row_lock = run
        phase[run] = "commit_claim"
        return
    phase[run] = "commit_nothing"


def commit_claim(run: Run) -> None:
    global attempts, held
    if phase[run] != "commit_claim":
        return
    attempts += 1
    held = True
    phase[run] = "erase"
    _free_row()


def commit_nothing(run: Run) -> None:
    if phase[run] != "commit_nothing":
        return
    phase[run] = "done"


def erase(run: Run, works: Literal[True, False]) -> None:
    global outside
    if phase[run] != "erase":
        return
    outside = "erased"
    phase[run] = "lock" if works else "fail"


def lock(run: Run) -> None:
    global user_lock
    if phase[run] != "lock":
        return
    if user_lock != "":
        phase[run] = "wait_user"
        return
    user_lock = run
    phase[run] = "delete"


def delete(run: Run) -> None:
    global row_lock
    if phase[run] != "delete":
        return
    row_lock = run
    phase[run] = "commit_delete"


def commit_delete(run: Run) -> None:
    global row, user
    if phase[run] != "commit_delete":
        return
    row = "gone"
    user = "gone"
    phase[run] = "done"
    _free_row()
    _free_user()


def fail(run: Run) -> None:
    global row_lock
    if phase[run] != "fail":
        return
    if row_lock != "":
        phase[run] = "wait_fail"
        return
    row_lock = run
    phase[run] = "commit_fail"


def commit_fail(run: Run) -> None:
    if phase[run] != "commit_fail":
        return
    phase[run] = "done"
    _free_row()


def crash(run: Run) -> None:
    global crashes_left
    if phase[run] in ("idle", "done", "crashed") or crashes_left == 0:
        return
    crashes_left -= 1
    phase[run] = "crashed"
    if row_lock == run:
        _free_row()
    if user_lock == run:
        _free_user()


def _erasing(run: str) -> bool:
    return phase[run] in (
        "erase",
        "lock",
        "wait_user",
        "delete",
        "commit_delete",
        "fail",
        "wait_fail",
        "commit_fail",
    )


def lapse() -> None:
    global held
    if not held or row_lock != "" or _erasing("a") or _erasing("b"):
        return
    held = False


def restored_means_nothing_was_erased() -> bool:
    return answer != "restored" or (outside == "kept" and user == "there")


def refused_only_once_erasing_started() -> bool:
    return answer != "refused" or attempts > 0


def one_run_erases_at_a_time() -> bool:
    return not (_erasing("a") and _erasing("b"))


def never_forgotten() -> bool:
    return row == "waiting" or answer == "restored" or user == "gone"
