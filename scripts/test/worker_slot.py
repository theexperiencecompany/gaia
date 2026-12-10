"""Claim a test-services slot for this process, as xdist gives each of its workers one.

The real-services fixtures key their Redis DB, databases and RabbitMQ vhost on
PYTEST_XDIST_WORKER. A process that claims slot n names itself gwn, so processes
running at once never share a database.
"""

from __future__ import annotations

import fcntl
import os
from pathlib import Path

#: Where the slot locks live: one directory per run.
SLOT_DIR_ENV = "MUTMUT_WORKER_SLOT_DIR"
#: How many slots exist; mutation.py sets it to the run's --max-children.
SLOT_COUNT_ENV = "MUTMUT_MAX_CHILDREN"
XDIST_WORKER_ENV = "PYTEST_XDIST_WORKER"

#: The held lock's descriptor: the process exiting closes it and frees the slot.
_held: list[int] = []


def claim_slot(slot_dir: Path, slots: int) -> int:
    """Lock the lowest free slot in slot_dir and return it; the lock lasts until this process exits."""
    for slot in range(slots):
        descriptor = os.open(slot_dir / f"slot-{slot}.lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(descriptor)
            continue
        _held.append(descriptor)
        return slot
    raise RuntimeError(f"all {slots} worker slots in {slot_dir} are held")


def enter_own_slot() -> None:
    """Name this process after the slot it holds, claiming one first if it has none."""
    if not _held:
        slot = claim_slot(Path(os.environ[SLOT_DIR_ENV]), int(os.environ[SLOT_COUNT_ENV]))
        os.environ[XDIST_WORKER_ENV] = f"gw{slot}"
