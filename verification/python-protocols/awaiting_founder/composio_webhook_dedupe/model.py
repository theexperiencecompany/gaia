"""Composio webhook dedupe: a redelivery is dropped as a duplicate only after a delivery was handled.

Rules: (1) one event is handled at most once; (2) a redelivery is acked as a duplicate only when an
earlier delivery of it was handled. Rule 2 fails: see the report in this folder's repro.py.

Why: Composio redelivers an event its endpoint answered with a non-2xx. If the retry is swallowed
as a duplicate, the event (a connection expiring, a trigger firing a workflow) is never acted on
until the dedupe key's hour runs out, or at all if Composio stops retrying before then.

Code (apps/api/app/api/v1/endpoints/webhook_composio.py), one atomic step per await:
  deliver   Composio POSTs the event; it redelivers after a non-2xx, at most 3 deliveries here
  claim     :229  SET webhook:composio:<id> 1 NX EX 3600; lost -> 200 "Duplicate webhook ignored"
  lookup    :170  integration_for_auth_config reads the instance's stored auth configs; a
                  transient failure raises -> 500, and nothing gives the claim back
  handled   :205  spawn_logged_task(_expire_connection ...) -> 200 "Connection event accepted"
  expire    the claim's EX 3600 lapsing
"""

claimed = False
handled = 0
deliveries = 0
acked = False
phase = "waiting"  # waiting -> claim -> lookup -> waiting, per delivery
dropped_as_duplicate = False


def deliver() -> None:
    global deliveries, phase
    if acked or phase != "waiting" or deliveries >= 3:
        return
    deliveries += 1
    phase = "claim"


def claim() -> None:
    global claimed, acked, phase, dropped_as_duplicate
    if phase != "claim":
        return
    if claimed:
        dropped_as_duplicate = True
        acked = True
        phase = "waiting"
        return
    claimed = True
    phase = "lookup"


def lookup(fails: bool) -> None:
    global handled, acked, phase
    if phase != "lookup":
        return
    phase = "waiting"
    if fails:
        return
    handled += 1
    acked = True


def expire() -> None:
    global claimed
    if not claimed:
        return
    claimed = False


def handles_at_most_once() -> bool:
    return handled <= 1


def drops_a_redelivery_only_after_handling() -> bool:
    return not dropped_as_duplicate or handled >= 1
