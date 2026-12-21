# Two Dodo subscription webhooks for one subscription, processed concurrently.
# Mirrors apps/api/app/services/payments/subscription_events.py apply_subscription_event:
#   read the row (subscription_events.py:466, plain SELECT, no FOR UPDATE)
#   stale check against the snapshot (:478, _is_stale)
#   diff desired vs the SNAPSHOT (:489, _changes) -> UNCHANGED returns without writing (:490)
#   conditional UPDATE ... WHERE last_event_at <= t (:502, subscriptions.py:83-91)
#   missing row + ACTIVATED -> INSERT (_create_row :320), UniqueConstraint(dodo_subscription_id)
# SERIAL variant: no two deliveries overlap; only arrival order varies.
# Rule: once every delivery is acknowledged, the row's status is what the newest event says.
from typing import Literal

Req = Literal["a", "b"]
Kind = Literal["activated", "renewed", "on_hold", "cancel_now"]

row_exists = True
row_status = "active"
row_last = 0

kind: dict[str, str] = {"a": "", "b": ""}
at: dict[str, int] = {"a": 0, "b": 0}
phase: dict[str, str] = {"a": "idle", "b": "idle"}
snap_exists: dict[str, bool] = {"a": False, "b": False}
snap_status: dict[str, str] = {"a": "", "b": ""}
snap_last: dict[str, int] = {"a": 0, "b": 0}
moves_dates: dict[str, bool] = {"a": False, "b": False}


def desired(k: str) -> str:
    if k == "activated" or k == "renewed":
        return "active"
    if k == "on_hold":
        return "on_hold"
    return "cancelled"


def send(req: Req, k: Kind, t: Literal[1, 2], dates: bool) -> None:
    # dates: the event carries billing dates that differ from the stored ones (renewal advances them).
    # Dodo stamps each event; the two events carry distinct timestamps.
    if phase[req] != "idle":
        return
    other = "b" if req == "a" else "a"
    if phase[other] != "idle" and at[other] == t:
        return
    kind[req] = k
    at[req] = t
    moves_dates[req] = dates and (k == "activated" or k == "renewed")
    phase[req] = "sent"


def read(req: Req) -> None:
    # Serial variant: a delivery is read and written while no other is mid-flight.
    if phase[req] != "sent":
        return
    other = "b" if req == "a" else "a"
    if phase[other] == "read":
        return
    snap_exists[req] = row_exists
    snap_status[req] = row_status
    snap_last[req] = row_last
    phase[req] = "read"


def write(req: Req) -> None:
    global row_exists, row_status, row_last
    if phase[req] != "read":
        return
    t = at[req]
    if not snap_exists[req]:
        if kind[req] != "activated":
            phase[req] = "sent"  # NO_ROW -> 409 DEFERRED, Dodo redelivers
            return
        if row_exists:
            phase[req] = "sent"  # unique violation -> FAILED -> 503, Dodo redelivers
            return
        row_exists = True
        row_status = "active"
        row_last = t
        phase[req] = "done"
        return
    if snap_last[req] > t:
        phase[req] = "done"  # STALE, acknowledged
        return
    want = desired(kind[req])
    if want == snap_status[req] and not moves_dates[req]:
        phase[req] = "done"  # UNCHANGED, acknowledged, nothing written
        return
    if row_last <= t:
        if want != snap_status[req]:  # _changes diffs against the snapshot
            row_status = want
        row_last = t
    phase[req] = "done"


def newest_event_wins() -> bool:
    if phase["a"] != "done" or phase["b"] != "done":
        return True
    newest = "a" if at["a"] > at["b"] else "b"
    return row_status == desired(kind[newest])
