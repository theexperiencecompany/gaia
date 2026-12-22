"""Give each mutant child running at once its own xdist worker id, so its test services are its own.

The suite isolates Redis DBs, Mongo databases and Postgres databases per
PYTEST_XDIST_WORKER (tests/helpers.py worker_*). mutmut forks its mutant
children without one, so every child was gw0 and a child's teardown flushed
another's keys: the services pool ran one mutant worker to stay correct.

A child claims the lowest free slot file under MUTMUT_WORKER_SLOT_DIR with a
POSIX lock the kernel drops when the child exits, and becomes gw<n + slot>, where
gw<n> is the id its lane was given (gw0 when it runs alone on the machine). mutmut
never runs more than MUTMUT_MAX_CHILDREN children at once, so a slot is always
free; none free means that bound broke, and the run stops instead of sharing.
"""

from __future__ import annotations

import errno
import fcntl
import os
from pathlib import Path
from typing import IO

import pytest

SLOT_DIR_ENV = "MUTMUT_WORKER_SLOT_DIR"
SLOTS_ENV = "MUTMUT_MAX_CHILDREN"
WORKER_ENV = "PYTEST_XDIST_WORKER"
MUTANT_MARK = "__mutmut_"

# Open for the life of the child: closing a handle releases its lock.
_held: list[IO[str]] = []


def claim_slot(directory: Path, slots: int) -> int:
    """Lock the lowest free slot file in directory and return its number."""
    for slot in range(slots):
        handle = (directory / str(slot)).open("a")
        try:
            fcntl.lockf(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            # POSIX lets a held lock answer either; anything else is a real failure.
            if exc.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            continue
        _held.append(handle)
        return slot
    raise pytest.UsageError(
        f"mutmut_worker_slot: all {slots} worker slots in {directory} are held — more mutant "
        f"children run at once than {SLOTS_ENV} allows, and two would share test services"
    )


def pytest_configure() -> None:
    if MUTANT_MARK not in os.environ.get("MUTANT_UNDER_TEST", "") or _held:
        return
    slot = claim_slot(Path(os.environ[SLOT_DIR_ENV]), int(os.environ[SLOTS_ENV]))
    first = int(os.environ.get(WORKER_ENV, "gw0").removeprefix("gw"))
    os.environ[WORKER_ENV] = f"gw{first + slot}"
