"""Completing a tracked todo, retried: a completion that died after the todo was marked done still tears its watches down.

Rule (todos.complete_stops_watches): every completion of a tracked todo ends with its watches
gone, however often the completion ran and wherever one of its runs died.

Code (apps/api/app/services/tracked_todo_service.py complete_tracked_todo), one await per step:
  get       :543 todo_repository.get, then :547 `if doc.completed: return True` (the idempotency guard)
  update    :558 todo_repository.update(completed=True, ...): the todo is done from here on
  teardown  :568 teardown_subscriptions: clear the watches (subscription_service.py:402)
  crash     a process dying (a deploy, a DB error) between any two steps
A retry (an ARQ redelivery, the sweep, the next trigger fire) is c2, started after c1 ended.
Sub-todos, the activity log and the parent wake are not modelled.
"""

from typing import Literal

Completer = Literal["c1", "c2"]

completed = False
watches = 1

phase: dict[str, str] = {"c1": "idle", "c2": "idle"}


def start(completer: Completer) -> None:
    if phase[completer] != "idle":
        return
    if completer == "c2" and phase["c1"] not in ("done", "crashed"):
        return
    phase[completer] = "get"


def get(completer: Completer) -> None:
    if phase[completer] != "get":
        return
    phase[completer] = "done" if completed else "update"


def update(completer: Completer) -> None:
    global completed
    if phase[completer] != "update":
        return
    completed = True
    phase[completer] = "teardown"


def teardown(completer: Completer) -> None:
    global watches
    if phase[completer] != "teardown":
        return
    watches = 0
    phase[completer] = "done"


def crash(completer: Completer) -> None:
    if phase[completer] in ("idle", "done", "crashed"):
        return
    phase[completer] = "crashed"


def a_finished_retry_leaves_no_watches() -> bool:
    return not (completed and phase["c2"] == "done" and watches > 0)
