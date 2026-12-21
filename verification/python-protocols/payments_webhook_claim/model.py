"""Dodo webhook claim: one delivery id changes billing state at most once, and a failed one keeps no claim.

Rules: (1) the payment is acted on (its outcome recorded and its analytics captured) at most once
per webhook-id; (2) a delivery is told "already processed" only when a committed outcome stands;
(3) no committed claim is ever left without its outcome, so a failed or crashed delivery never
turns Dodo's redelivery away.

Why: Dodo redelivers until it hears 2xx and humans redeliver by hand; two deliveries of one id
can race on two API pods. Acting twice double-counts revenue; a stranded claim refuses the retry
and the payment never lands.

Code (apps/api/app/services/payments/payment_webhook_service.py process_webhook, one unit of work;
apps/api/app/db/repositories/processed_webhooks.py), one Postgres statement per step:
  claim     processed_webhooks.py:44  INSERT ... ON CONFLICT (webhook_id) DO NOTHING RETURNING
            on a row another delivery inserted and has not committed, it waits for that
            transaction: a commit then returns no row (False), a rollback lets the insert land
  record    processed_webhooks.py:63  UPDATE processed_webhooks SET <outcome>   (service :199)
  commit    unit_of_work.py:137       COMMIT; then the after-commit effects (analytics capture)
  rollback  unit_of_work.py:129       ROLLBACK when the unit raised
A fault (at most one, as tla-py's --max-faults default) at a statement either drops the
connection before it runs (the server rolls the transaction back, freeing its locks) or loses the
reply after it ran (TimeoutError; a COMMIT that landed stays). A crash is the process dying where
the delivery is: the connection drops, the server rolls back. Both deliveries carry the same body,
payment.succeeded; FAILED is what the service answers any error with (:226).
"""

from typing import Literal

Delivery = Literal["d1", "d2"]
Fault = Literal["none", "before", "after"]

row = "absent"  # the committed processed_webhooks row: absent | claimed | recorded
holder = ""  # the delivery whose open transaction holds an uncommitted claim row
effects = 0
faults_left = 1

phase: dict[str, str] = {"d1": "idle", "d2": "idle"}
answer: dict[str, str] = {"d1": "", "d2": ""}


def _end_claim() -> None:
    """End the holder's transaction: a delivery waiting on its claim row resumes its insert."""
    global holder
    holder = ""
    for waiter in ("d1", "d2"):
        if phase[waiter] != "waiting":
            continue
        if row == "recorded":
            phase[waiter] = "commit"
        else:
            holder = waiter
            phase[waiter] = "record"


def _spend(fault: str) -> bool:
    """Spend the fault budget on fault; False when none is left."""
    global faults_left
    if fault == "none":
        return True
    if faults_left == 0:
        return False
    faults_left -= 1
    return True


def start(delivery: Delivery) -> None:
    if phase[delivery] != "idle":
        return
    phase[delivery] = "claim"


def claim(delivery: Delivery, fault: Fault) -> None:
    global holder
    if phase[delivery] != "claim":
        return
    if fault == "after" and holder != "":
        return
    spent = _spend(fault)
    if not spent:
        return
    if fault == "before":
        phase[delivery] = "rollback"
        return
    if holder != "":
        phase[delivery] = "waiting"
        return
    if row != "absent":
        phase[delivery] = "rollback" if fault == "after" else "commit"
        return
    holder = delivery
    phase[delivery] = "rollback" if fault == "after" else "record"


def record(delivery: Delivery, fault: Fault) -> None:
    if phase[delivery] != "record":
        return
    spent = _spend(fault)
    if not spent:
        return
    phase[delivery] = "commit" if fault == "none" else "rollback"
    if fault == "before":
        _end_claim()


def commit(delivery: Delivery, fault: Fault) -> None:
    global row, effects
    if phase[delivery] != "commit":
        return
    spent = _spend(fault)
    if not spent:
        return
    phase[delivery] = "done"
    answer[delivery] = "ignored" if fault == "none" else "failed"
    if holder != delivery:
        return
    if fault != "before":
        row = "recorded"
    if fault == "none":
        effects += 1
        answer[delivery] = "processed"
    _end_claim()


def rollback(delivery: Delivery) -> None:
    if phase[delivery] != "rollback":
        return
    phase[delivery] = "done"
    answer[delivery] = "failed"
    if holder == delivery:
        _end_claim()


def crash(delivery: Delivery) -> None:
    if phase[delivery] in ("idle", "done", "crashed"):
        return
    spent = _spend("crash")
    if not spent:
        return
    phase[delivery] = "crashed"
    if holder == delivery:
        _end_claim()


def acted_at_most_once() -> bool:
    return effects <= 1


def ignored_only_after_a_recorded_outcome() -> bool:
    told_ignored = answer["d1"] == "ignored" or answer["d2"] == "ignored"
    return not told_ignored or row == "recorded"


def no_claim_without_its_outcome() -> bool:
    return row != "claimed"
