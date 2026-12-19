"""Wiping a user's memory while an ingestion of theirs is running: the wipe is not total.

Rule (memory.wipe_is_total): after "clear all memory" nothing of the user's memory stands, and
nothing that was running for it brings facts back.

Code (apps/api/app/memory/), one await per step:
  extract   ingestion.py:374 retain: the extraction LLM call, which runs for seconds
  write     ingestion.py:430 _apply_reconciled: the facts it extracted are inserted
  wipe      management.py:293 delete_all: cancel_consolidation, then one transaction deleting every
            memory table for the user (pg_store/maintenance.py:76), vectors, the cap counter
  crash     a process dying between any two steps
Nothing in retain asks whether a wipe happened after it began; cancel_consolidation (:298) only
stops the debounced waiter, not a retain, nor the backfill's inline consolidate().
"""

from typing import Literal

Actor = Literal["r", "w"]

facts = 0

phase: dict[str, str] = {"r": "idle", "w": "idle"}


def start(actor: Actor) -> None:
    if phase[actor] != "idle":
        return
    phase[actor] = "extract" if actor == "r" else "wipe"


def extract(actor: Actor) -> None:
    if actor != "r" or phase["r"] != "extract":
        return
    phase["r"] = "write"


def write(actor: Actor) -> None:
    global facts
    if actor != "r" or phase["r"] != "write":
        return
    facts += 1
    phase["r"] = "done"


def wipe(actor: Actor) -> None:
    global facts
    if actor != "w" or phase["w"] != "wipe":
        return
    facts = 0
    phase["w"] = "done"


def crash(actor: Actor) -> None:
    if phase[actor] in ("idle", "done", "crashed"):
        return
    phase[actor] = "crashed"


def a_finished_wipe_leaves_no_facts() -> bool:
    return not (phase["w"] == "done" and phase["r"] in ("done", "crashed") and facts > 0)
