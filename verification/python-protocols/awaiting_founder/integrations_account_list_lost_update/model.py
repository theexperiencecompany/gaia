"""A connect and an expiry on one integration's account list both land, whatever their order.

Rules: (1) once a connect has committed, the connected account is stored; (2) once an expiry has
committed, the account it killed reads dead. Both fail: see repro.py in this folder.
Why: a user who connects a second Gmail while the first one's grant is being marked dead (the
Composio webhook, or a tool call that hit the dead grant) loses one of the two writes: the new
account vanishes from GAIA (it stays connected at Composio), or the dead one is alive again and the
workflows bound to it keep failing with nothing paused. The connect takes the user's advisory
lock on the integration; the expiry does not, and both write the WHOLE account list.

Code, one Postgres statement per step (apps/api/app/services/integrations/):
  connect  integration_account_lifecycle.py:161 record_connected_account, one unit of work:
    lock    :171 lock_record: pg_advisory_xact_lock(user, integration) (user_integrations.py:179-190)
    read    :171 the record, fresh (user_integrations.py:197)
    write1  :187 save_accounts -> user_integrations.py:528 INSERT ... ON CONFLICT DO UPDATE (status), row lock
    delete  user_integrations.py:229 DELETE the account rows not in the list it read
    insert  user_integrations.py:242 INSERT ... ON CONFLICT DO UPDATE every account of that list
    write2  user_integrations.py:531 INSERT ... ON CONFLICT DO UPDATE (primary)
    commit  unit_of_work.py:137
  expire   integration_expiry.py:70 expire_account, no lock:
    read    :92 get_account_record (a cached read: its own unit)  readc: its COMMIT
    write1..commit  :115 save_accounts of the list it read with the account marked dead (same five steps)
A statement meeting the other actor's uncommitted row lock waits for it to end, then runs on in
the same step. Not modelled: faults, a second connect (the advisory lock serialises those).
"""

from typing import Literal

Actor = Literal["c", "e"]

# Committed state: the connected account (ca_two) is stored; the old account (ca_one) is dead.
stored_two = False
one_dead = False
holder = ""  # the actor whose open transaction holds the user_integrations row lock
holders = 0  # how many actors hold it (the rule of the lock: at most one)

phase: dict[str, str] = {"c": "idle", "e": "idle"}
saw_one_dead = False  # the connect's read
saw_two = False  # the expiry's read


def _wake() -> None:
    """Run on the waiting statement once the row lock is free: it takes the lock."""
    global holder, holders
    for waiter in ("c", "e"):
        if phase[waiter] == "waiting":
            holder = waiter
            holders += 1
            phase[waiter] = "delete"


def start(actor: Actor) -> None:
    if phase[actor] != "idle":
        return
    phase[actor] = "lock" if actor == "c" else "read"


def lock(actor: Actor) -> None:
    if phase[actor] != "lock":
        return
    phase[actor] = "read"


def read(actor: Actor) -> None:
    global saw_one_dead, saw_two
    if phase[actor] != "read":
        return
    if actor == "c":
        saw_one_dead = one_dead
        phase[actor] = "write1"
    else:
        saw_two = stored_two
        phase[actor] = "readc"


def readc(actor: Actor) -> None:
    if phase[actor] != "readc":
        return
    phase[actor] = "write1"


def write1(actor: Actor) -> None:
    global holder, holders
    if phase[actor] != "write1":
        return
    if holder != "":
        phase[actor] = "waiting"
        return
    holder = actor
    holders += 1
    phase[actor] = "delete"


def delete(actor: Actor) -> None:
    if phase[actor] != "delete":
        return
    phase[actor] = "insert"


def insert(actor: Actor) -> None:
    if phase[actor] != "insert":
        return
    phase[actor] = "write2"


def write2(actor: Actor) -> None:
    if phase[actor] != "write2":
        return
    phase[actor] = "commit"


def commit(actor: Actor) -> None:
    global stored_two, one_dead, holder, holders
    if phase[actor] != "commit":
        return
    if actor == "c":
        stored_two = True
        one_dead = saw_one_dead
    else:
        one_dead = True
        stored_two = saw_two
    phase[actor] = "done"
    holder = ""
    holders -= 1
    _wake()


def row_lock_is_exclusive() -> bool:
    return holders <= 1


def a_committed_connect_is_stored() -> bool:
    return phase["c"] != "done" or stored_two


def a_committed_expiry_reads_dead() -> bool:
    return phase["e"] != "done" or one_dead
