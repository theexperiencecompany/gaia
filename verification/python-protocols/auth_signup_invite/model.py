"""One invite admits one account, and a refused sign-up leaves nothing behind.

Rules: (1) however many sign-ups present one invite, at most one account is created; (2) a refused
sign-up leaves no user row and no credential behind. (A sign-up whose email is already registered
is refused before the invite is spent: probe_registered_email.py.)
Why: an invite link is forwarded, double-clicked and retried; each account it admits is a member of
the administrator's instance. A spent link that created nobody strands the invitee.

Code, one Postgres statement per step (apps/api/app/api/v1/endpoints/auth_local.py signup :143-212 and
app/services/members_service.py; an administrator exists, registration is invite-only):
  exists   :163 admin_exists SELECT auth_credentials                       existsc: its COMMIT
  invite   :166 admit_member -> ensure_invite_redeemable: SELECT auth_invites live (members_service.py:99-109)   invitec: COMMIT;
           a spent invite ends the sign-up here: 403 invite_invalid
  email    :168 get_by_email SELECT users                                   emailc: COMMIT
  user     :203 INSERT users role=member (one unit of work from here)
  cred     :206 INSERT auth_credentials (no slot: nothing to conflict with)
  redeem   :209 redeem_admission (members_service.py:123-135) -> UPDATE auth_invites SET used_at WHERE token_hash AND
           used_at IS NULL ... (local_invites.py:39): meeting the other's uncommitted spend it waits, re-checks its WHERE
           on the committed row and finds none; None -> invite_invalid -> rollback
  commit   unit_of_work.py:137; rollback unit_of_work.py:129
Actors a and b sign up with new emails. Not modelled: faults,
expiry, and an admin revoking the invite (the same conditional UPDATE refuses it).
"""

from typing import Literal

Actor = Literal["a", "b"]

spent = False  # the committed invite is used
users_n = 0  # committed member users rows created by a sign-up
creds_n = 0
admitted = 0
holder = ""  # the actor whose open transaction holds the invite row's uncommitted spend

phase: dict[str, str] = {"a": "idle", "b": "idle"}
saw_spent: dict[str, bool] = {"a": False, "b": False}
answer: dict[str, str] = {"a": "", "b": ""}  # created | invalid (invite_invalid)


def _wake() -> None:
    """Run on the waiting spend once the invite row's holder ended: it re-checks the committed row."""
    global holder
    for waiter in ("a", "b"):
        if phase[waiter] == "waiting":
            if spent:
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
    phase[actor] = "existsc"


def existsc(actor: Actor) -> None:
    if phase[actor] != "existsc":
        return
    phase[actor] = "invite"


def invite(actor: Actor) -> None:
    if phase[actor] != "invite":
        return
    saw_spent[actor] = spent
    phase[actor] = "invitec"


def invitec(actor: Actor) -> None:
    if phase[actor] != "invitec":
        return
    if saw_spent[actor]:
        answer[actor] = "invalid"
    phase[actor] = "done" if saw_spent[actor] else "email"


def email(actor: Actor) -> None:
    if phase[actor] != "email":
        return
    phase[actor] = "emailc"


def emailc(actor: Actor) -> None:
    if phase[actor] != "emailc":
        return
    phase[actor] = "user"


def user(actor: Actor) -> None:
    if phase[actor] != "user":
        return
    phase[actor] = "cred"


def cred(actor: Actor) -> None:
    if phase[actor] != "cred":
        return
    phase[actor] = "redeem"


def redeem(actor: Actor) -> None:
    global holder
    if phase[actor] != "redeem":
        return
    if holder != "":
        phase[actor] = "waiting"
        return
    if spent:
        phase[actor] = "rollback"
        return
    holder = actor
    phase[actor] = "commit"


def commit(actor: Actor) -> None:
    global spent, users_n, creds_n, admitted, holder
    if phase[actor] != "commit":
        return
    spent = True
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
    answer[actor] = "invalid"
    phase[actor] = "done"
    if holder == actor:
        holder = ""
        _wake()


def an_invite_admits_at_most_one_account() -> bool:
    return admitted <= 1


def a_refused_sign_up_leaves_no_rows() -> bool:
    return users_n == admitted and creds_n == admitted
