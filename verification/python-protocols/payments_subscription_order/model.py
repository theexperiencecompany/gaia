"""Two reports of one subscription: whatever order they land in, the newest one stands.

Rules: (1) once both reports are answered, the row says what the newest one that found or made it
said; (2) and carries that report's clock, so a third, older one is recognised; (3) a report of a
payment never fails because the other one wrote the subscription first.

Why: Dodo's webhook, its retries and the buyer's own payment confirmation all report the same
subscription, at the same moment or hours apart. An older "on hold" winning puts a paying user
behind the paywall; a failed confirmation tells someone who just paid that they did not.

Code (apps/api/app/services/payments/subscription_events.py apply_subscription_event, one unit of
work; apps/api/app/db/repositories/subscriptions.py), one Postgres statement per step:
  read      get_by_seller_id(lock=True)   SELECT ... FOR UPDATE; waits for a report holding the row,
            then reads what that one committed. A row not committed yet reads as absent
  insert    create_if_absent            INSERT ... ON CONFLICT DO NOTHING RETURNING; waits for an
            uncommitted insert of the same subscription, then inserts nothing if it committed
  update    apply_update_by_seller_id     the changed fields and the clock, or the clock alone
  owe       outbox_repository.add       only when the status changed or the row is new; its lock
            on the user's moves is never waited for here, as the row is already held
  finish    COMMIT
The two reports are "old" (at 1) and "new" (at 2); a row that already exists is active, at 0. A
crash is the process dying where the report is: the server rolls back and frees the row. Not
modelled: the delivery's claim (payments_webhook_claim) and the after-commit effects.
"""

from typing import Literal

Report = Literal["old", "new"]
Kind = Literal["active", "on_hold"]

seeded = False
row = "absent"  # the committed row: absent | active | on_hold
clock = 0  # the committed row's last_event_at
holder = ""  # the report holding the row, or an uncommitted insert of it
crashes_left = 1

at: dict[str, int] = {"old": 1, "new": 2}
kind: dict[str, str] = {"old": "", "new": ""}
phase: dict[str, str] = {"old": "idle", "new": "idle"}
seen: dict[str, str] = {"old": "", "new": ""}  # the status the report decided from
pending: dict[str, str] = {"old": "", "new": ""}  # what its commit will leave
answer: dict[str, str] = {"old": "", "new": ""}


def _decide(report: str) -> None:
    """Choose the next statement from the row as this report just read it."""
    global holder
    if row == "absent":
        if kind[report] == "active":
            phase[report] = "insert"
        else:
            phase[report] = "finish"
            answer[report] = "no_row"
        return
    holder = report
    seen[report] = row
    if clock > at[report]:
        phase[report] = "finish"
        answer[report] = "stale"
    else:
        phase[report] = "update"


def _release(report: str) -> None:
    """End the holder's transaction: a report waiting on it runs on."""
    global holder
    if holder != report:
        return
    holder = ""
    for waiter in ("old", "new"):
        if phase[waiter] == "read_waits":
            _decide(waiter)
        elif phase[waiter] == "insert_waits":
            if row == "absent":
                holder = waiter
                pending[waiter] = "active"
                answer[waiter] = "created"
                phase[waiter] = "owe"
            else:
                phase[waiter] = "read"


def seed(existing: bool) -> None:
    global seeded, row
    if seeded:
        return
    seeded = True
    if existing:
        row = "active"


def start(report: Report, reported: Kind) -> None:
    if not seeded or phase[report] != "idle":
        return
    kind[report] = reported
    phase[report] = "read"


def read(report: Report) -> None:
    if phase[report] != "read":
        return
    if holder != "" and row != "absent":
        phase[report] = "read_waits"
        return
    _decide(report)


def insert(report: Report) -> None:
    global holder
    if phase[report] != "insert":
        return
    if holder != "" and row == "absent":
        phase[report] = "insert_waits"
        return
    if row != "absent":
        phase[report] = "read"
        return
    holder = report
    pending[report] = "active"
    answer[report] = "created"
    phase[report] = "owe"


def update(report: Report) -> None:
    if phase[report] != "update":
        return
    if kind[report] == seen[report]:
        pending[report] = row
        answer[report] = "unchanged"
        phase[report] = "finish"
    else:
        pending[report] = kind[report]
        answer[report] = "applied"
        phase[report] = "owe"


def owe(report: Report) -> None:
    if phase[report] != "owe":
        return
    phase[report] = "finish"


def finish(report: Report) -> None:
    global row, clock
    if phase[report] != "finish":
        return
    phase[report] = "done"
    if pending[report] != "":
        row = pending[report]
        clock = at[report]
    _release(report)


def crash(report: Report) -> None:
    global crashes_left
    if phase[report] in ("idle", "done", "crashed") or crashes_left == 0:
        return
    crashes_left -= 1
    phase[report] = "crashed"
    _release(report)


def _settled() -> bool:
    return phase["old"] in ("done", "crashed") and phase["new"] in ("done", "crashed")


def _landed(report: str) -> bool:
    return phase[report] == "done" and answer[report] != "no_row"


def the_newest_report_stands() -> bool:
    if not _settled():
        return True
    if _landed("new"):
        return row == kind["new"]
    return not _landed("old") or row == kind["old"]


def the_clock_is_the_newest_reports() -> bool:
    if not _settled():
        return True
    if _landed("new"):
        return clock == 2
    return not _landed("old") or clock == 1


def no_report_fails_for_coming_second() -> bool:
    return answer["old"] != "error" and answer["new"] != "error"
