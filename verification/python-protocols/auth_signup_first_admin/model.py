"""On a fresh self-host instance two sign-ups arrive together: exactly one becomes the administrator.

Rules: (1) at most one account is created (the administrator); (2) a sign-up that is refused
leaves no user row behind (the user is inserted before the credential that decides the claim);
(3) a sign-up that finds the administrator already there is refused as registration closed.
Why: the first account owns the instance; two administrators, or a stranded user row that locks an
email out of signing up again, are the failure.

Code, one Postgres statement per step (apps/api/app/api/v1/endpoints/auth_local.py signup :143-212;
both actors sign up with different emails and no invite, registration invite-only):
  exists   :163 admin_exists SELECT auth_credentials slot=admin            existsc: its COMMIT
  policy   :166 admit_member -> get_registration_policy SELECT instance_settings (members_service.py:109, :53;
           only when an administrator was seen)                                                          policyc: its COMMIT
  email    :168 get_by_email SELECT users                                    emailc: its COMMIT
           with an administrator seen the sign-up now ends: 403 registration_closed
  user     :189 INSERT users role=admin (one unit of work from here, :183)
  cred     :192 INSERT auth_credentials slot=admin ON CONFLICT DO NOTHING (partial unique index on the slot):
           meeting the other's uncommitted slot it waits for that transaction; a commit then returns no row
  commit   unit_of_work.py:137; rollback unit_of_work.py:129 after :199 registration_closed was raised
Not modelled: faults, and a sign-up with the same email (the users.email unique key refuses it).
"""

from typing import Literal

Actor = Literal["a", "b"]

admin = False  # the committed administrator credential exists
users_n = 0  # committed users rows
creds_n = 0  # committed auth_credentials rows
admitted = 0  # sign-ups that created an account
holder = ""  # the actor whose open transaction holds the uncommitted admin slot

phase: dict[str, str] = {"a": "idle", "b": "idle"}
saw_admin: dict[str, bool] = {"a": False, "b": False}
answer: dict[str, str] = {"a": "", "b": ""}  # created | closed (403 registration_closed)


def _wake() -> None:
    """Run on the waiting claim once the slot's holder ended: it sees the holder's row, or the slot free."""
    global holder
    for waiter in ("a", "b"):
        if phase[waiter] == "waiting":
            if admin:
                phase[waiter] = "rollback"
            else:
                holder = waiter
                phase[waiter] = "commit"


def start(actor: Actor) -> None:
    if phase[actor] != "idle":
        return
    phase[actor] = "exists"


def exists(actor: Actor) -> None:
    if phase[actor] != "exists":
        return
    saw_admin[actor] = admin
    phase[actor] = "existsc"


def existsc(actor: Actor) -> None:
    if phase[actor] != "existsc":
        return
    phase[actor] = "policy" if saw_admin[actor] else "email"


def policy(actor: Actor) -> None:
    if phase[actor] != "policy":
        return
    phase[actor] = "policyc"


def policyc(actor: Actor) -> None:
    if phase[actor] != "policyc":
        return
    phase[actor] = "email"


def email(actor: Actor) -> None:
    if phase[actor] != "email":
        return
    phase[actor] = "emailc"


def emailc(actor: Actor) -> None:
    if phase[actor] != "emailc":
        return
    if saw_admin[actor]:
        answer[actor] = "closed"
    phase[actor] = "done" if saw_admin[actor] else "user"


def user(actor: Actor) -> None:
    if phase[actor] != "user":
        return
    phase[actor] = "cred"


def cred(actor: Actor) -> None:
    global holder
    if phase[actor] != "cred":
        return
    if holder != "":
        phase[actor] = "waiting"
        return
    if admin:
        phase[actor] = "rollback"
        return
    holder = actor
    phase[actor] = "commit"


def commit(actor: Actor) -> None:
    global admin, users_n, creds_n, admitted, holder
    if phase[actor] != "commit":
        return
    admin = True
    users_n += 1
    creds_n += 1
    admitted += 1
    holder = ""
    answer[actor] = "created"
    phase[actor] = "done"
    _wake()


def rollback(actor: Actor) -> None:
    global holder
    if phase[actor] != "rollback":
        return
    answer[actor] = "closed"
    phase[actor] = "done"
    if holder == actor:
        holder = ""
        _wake()


def at_most_one_account_is_created() -> bool:
    return admitted <= 1


def a_refused_sign_up_leaves_no_user() -> bool:
    return users_n == creds_n
