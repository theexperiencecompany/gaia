"""Two accounts connecting at once both land, and a reconnect owes the replaced account's revoke with the swap.

Rules: (1) once both connects committed, both accounts are stored (the reconnect's and the new
one); (2) a committed reconnect left the replaced account out and owes its provider revoke, in
the same commit (the outbox row), never one without the other; (3) the user's advisory lock on
the integration is held by one connect at a time.
Why: the account list is read, changed and written whole; without the lock one connect erases the
other, and a swap without its owed revoke leaves a live grant at the provider that GAIA forgot.

Code, one Postgres statement per step (apps/api/app/services/integrations/integration_account_lifecycle.py
record_connected_account :161, one unit of work; both actors are connects, "r" the reconnect, "n" the new account):
  lock     :171 lock_record: pg_advisory_xact_lock(user, integration) (user_integrations.py:179-190); waits for the other connect's commit
  read     :171 the record, fresh (user_integrations.py:197)
  write1   :187 save_accounts -> user_integrations.py:528 INSERT ... ON CONFLICT DO UPDATE (status)
  delete   user_integrations.py:229 DELETE the account rows not in the list read
  insert   user_integrations.py:242 INSERT ... ON CONFLICT DO UPDATE every account of the list
  write2   user_integrations.py:531 INSERT ... ON CONFLICT DO UPDATE (primary)
  outbox   :191 outbox_repository.add: the revoke owed for the replaced account (reconnect only)
  commit   unit_of_work.py:137
The old account ca_one starts stored and connected; r connects ca_one_b (same identity, so it
replaces ca_one), n connects ca_two. Not modelled: faults, and the expiry (see
awaiting_founder/integrations_account_list_lost_update).
"""

from typing import Literal

Actor = Literal["r", "n"]

one = True  # the old account ca_one is stored
one_b = False  # the reconnect's account is stored
two = False  # the new account is stored
owed = False  # the outbox row owing ca_one's revoke exists
lock_holder = ""
holders = 0

phase: dict[str, str] = {"r": "idle", "n": "idle"}
saw_two = False  # the reconnect's read
saw_one = False  # the new account's read
saw_one_b = False


def _wake() -> None:
    """Run on the waiting connect once the advisory lock is free: it takes the lock and reads."""
    global lock_holder, holders
    for waiter in ("r", "n"):
        if phase[waiter] == "waiting":
            lock_holder = waiter
            holders += 1
            phase[waiter] = "read"


def start(actor: Actor) -> None:
    if phase[actor] != "idle":
        return
    phase[actor] = "lock"


def lock(actor: Actor) -> None:
    global lock_holder, holders
    if phase[actor] != "lock":
        return
    if lock_holder != "":
        phase[actor] = "waiting"
        return
    lock_holder = actor
    holders += 1
    phase[actor] = "read"


def read(actor: Actor) -> None:
    global saw_two, saw_one, saw_one_b
    if phase[actor] != "read":
        return
    if actor == "r":
        saw_two = two
    else:
        saw_one = one
        saw_one_b = one_b
    phase[actor] = "write1"


def write1(actor: Actor) -> None:
    if phase[actor] != "write1":
        return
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
    phase[actor] = "outbox" if actor == "r" else "commit"


def outbox(actor: Actor) -> None:
    if phase[actor] != "outbox":
        return
    phase[actor] = "commit"


def commit(actor: Actor) -> None:
    global one, one_b, two, owed, lock_holder, holders
    if phase[actor] != "commit":
        return
    if actor == "r":
        one = False
        one_b = True
        two = saw_two
        owed = True
    else:
        two = True
        one = saw_one
        one_b = saw_one_b
    phase[actor] = "done"
    lock_holder = ""
    holders -= 1
    _wake()


def advisory_lock_is_exclusive() -> bool:
    return holders <= 1


def both_connected_accounts_survive() -> bool:
    return phase["r"] != "done" or phase["n"] != "done" or (two and one_b)


def a_swap_owes_its_revoke_with_it() -> bool:
    return not one_b or (owed and not one)
