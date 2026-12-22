"""A password change is accepted only while the password it names is still the current one.

Rules: (1) a change commits only if the credential still holds the password the change was verified
against ("after a change the old one fails" holds for the change that follows, not for one already
verifying); (2) the row lock on the credential is held by one writer at a time.
Rule 1 fails: see repro.py in this folder.
Why: two changes made with the same current password (a retried request, two tabs, an attacker who
learned the old password a moment before the owner rotated it) both succeed, and the later one
silently replaces the owner's new password with one the owner never saw and leaves both sessions valid.

Code, one Postgres statement per step (apps/api/app/api/v1/endpoints/auth_local.py change_password :257-318;
each repository call is its own unit of work: statement, then COMMIT):
  read    :287 get_by_user_id SELECT auth_credentials          readc: its COMMIT
          verify_password(current) and the new hash run here, in the process, between two statements
  write   :304 local_credentials_repository.update: UPDATE auth_credentials SET password_hash,
          token_version = (the read's) + 1 WHERE user_id   (no condition on the password or version read)
  commit  unit_of_work.py:137
Actors c1 and c2 are two change requests sent with the same current password P0, setting P1 and P2.
A write meeting the other's uncommitted row waits for its COMMIT, then applies to the new version of the
row. Both requests carry the current password P0: one that finds the stored password already changed fails
the verify (401) and writes nothing. Not modelled: faults.
"""

from typing import Literal

Actor = Literal["c1", "c2"]

stored = "P0"  # the committed password
holder = ""
holders = 0
accepted_stale = False

phase: dict[str, str] = {"c1": "idle", "c2": "idle"}
verified_against: dict[str, str] = {"c1": "", "c2": ""}
new_password: dict[str, str] = {"c1": "P1", "c2": "P2"}


def _wake() -> None:
    """Run on the waiting UPDATE once the row lock is free: it applies to the new version of the row."""
    global holder, holders
    for waiter in ("c1", "c2"):
        if phase[waiter] == "waiting":
            holder = waiter
            holders += 1
            phase[waiter] = "commit"


def start(actor: Actor) -> None:
    if phase[actor] != "idle":
        return
    phase[actor] = "read"


def read(actor: Actor) -> None:
    if phase[actor] != "read":
        return
    verified_against[actor] = stored
    phase[actor] = "readc"


def readc(actor: Actor) -> None:
    if phase[actor] != "readc":
        return
    phase[actor] = "write" if verified_against[actor] == "P0" else "done"


def write(actor: Actor) -> None:
    global holder, holders
    if phase[actor] != "write":
        return
    if holder != "":
        phase[actor] = "waiting"
        return
    holder = actor
    holders += 1
    phase[actor] = "commit"


def commit(actor: Actor) -> None:
    global stored, holder, holders, accepted_stale
    if phase[actor] != "commit":
        return
    if verified_against[actor] != stored:
        accepted_stale = True
    stored = new_password[actor]
    phase[actor] = "done"
    holder = ""
    holders -= 1
    _wake()


def the_credential_row_has_one_writer() -> bool:
    return holders <= 1


def a_change_needs_the_password_that_is_current() -> bool:
    return not accepted_stale
