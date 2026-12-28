"""make_scheduler must serialize a user's syncs and coalesce bursts.

Two writes to one todo inside a single agent turn (edit canvas.md, then write
activity.md, each also appending log.md) schedule several fire-and-forget
syncs ~100 ms apart. Each sync fetched its own Postgres snapshot; with nothing
serializing them, the sync holding the older snapshot could finish last and
leave the disk projection stale, marker and all, until the next unrelated
write. Seen live on the dockered stack: activity.md empty on JuiceFS while
Postgres held the entry.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import threading
from typing import TypedDict
from unittest.mock import patch

import pytest

from app.services._vfs_scheduler import HashedSyncSpec, make_scheduler, run_hashed_sync
from app.services.storage import _vfs_common
from app.services.storage.workspace_path import WorkspacePath
from tests._harness.waits import quiet

_MOD = "app.services._vfs_scheduler"


@pytest.fixture
def mounted():
    with patch(f"{_MOD}._is_mounted", return_value=True):
        yield


@pytest.mark.unit
async def test_a_slower_older_sync_cannot_overwrite_a_newer_one(mounted) -> None:
    snapshots = iter(["v1", "v2"])
    v1_may_finish = asyncio.Event()
    disk: list[str] = []

    async def sync(user_id: str) -> int:
        seen = next(snapshots)
        if seen == "v1":
            await v1_may_finish.wait()
        disk.append(seen)
        return 1

    schedule = make_scheduler(sync, log_name="test")
    schedule("u1")
    await quiet()  # v1 has taken its snapshot and is mid-flight
    schedule("u1")  # the second write landed after v1's snapshot
    await quiet()  # v2 would finish here, were it let in beside v1
    v1_may_finish.set()
    await quiet()

    assert disk == ["v1", "v2"]


@pytest.mark.unit
async def test_a_burst_runs_the_sync_at_most_twice(mounted) -> None:
    """One in flight plus one catch-up run; the rest of the burst coalesces."""
    runs = 0
    gate = asyncio.Event()

    async def sync(user_id: str) -> int:
        nonlocal runs
        runs += 1
        await gate.wait()
        return 0

    schedule = make_scheduler(sync, log_name="test")
    schedule("u1")
    await quiet()  # the first sync is in flight, blocked on the gate
    for _ in range(5):
        schedule("u1")
    assert runs == 1
    gate.set()
    await quiet()

    assert runs == 2


@pytest.mark.unit
async def test_schedules_before_the_first_snapshot_coalesce_into_one_run(mounted) -> None:
    """Writes that land before the sync fetches are already in its snapshot."""
    runs = 0

    async def sync(user_id: str) -> int:
        nonlocal runs
        runs += 1
        return 0

    schedule = make_scheduler(sync, log_name="test")
    for _ in range(4):
        schedule("u1")
    await quiet()

    assert runs == 1


@pytest.mark.unit
async def test_users_do_not_serialize_each_other(mounted) -> None:
    started: list[str] = []
    gate = asyncio.Event()

    async def sync(user_id: str) -> int:
        started.append(user_id)
        await gate.wait()
        return 0

    schedule = make_scheduler(sync, log_name="test")
    schedule("u1")
    schedule("u2")
    await asyncio.sleep(0)

    assert sorted(started) == ["u1", "u2"]
    gate.set()
    await quiet()


@pytest.mark.unit
async def test_a_failing_sync_does_not_wedge_the_user(mounted) -> None:
    calls = 0

    async def sync(user_id: str) -> int:
        nonlocal calls
        calls += 1
        raise RuntimeError("juicefs hiccup")

    schedule = make_scheduler(sync, log_name="test")
    schedule("u1")
    await quiet()
    schedule("u1")
    await quiet()

    assert calls == 2


class _Doc(TypedDict):
    id: str
    v: str


def _spec(docs: list[_Doc]) -> HashedSyncSpec[_Doc]:
    async def fetch(user_id: str) -> list[_Doc]:
        return docs if user_id == "u1" else []

    return HashedSyncSpec(
        fs_op="test",
        fetch_fn=fetch,
        per_doc_sig_fn=lambda doc: doc["v"],
        materialize_fn=lambda _root, written, _guide: len(written),
        guide_md="",
        catalog_marker_path_fn=lambda root: root / ".catalog.v",
        log_name="test",
    )


@pytest.mark.regression
async def test_the_catalog_marker_is_read_and_written_off_the_event_loop(
    mounted, tmp_path: Path
) -> None:
    """The mount is JuiceFS: a marker read or write is a network round trip."""
    loop_thread = threading.get_ident()
    marker_threads: list[int] = []

    def read(path: WorkspacePath) -> str | None:
        marker_threads.append(threading.get_ident())
        return _vfs_common.read_marker(path)

    def write(path: WorkspacePath, value: str) -> None:
        marker_threads.append(threading.get_ident())
        _vfs_common.write_marker(path, value)

    spec = _spec([{"id": "d1", "v": "1"}])
    with (
        patch(f"{_MOD}.user_workspace_path", return_value=WorkspacePath(tmp_path)),
        patch(f"{_MOD}.read_marker", side_effect=read),
        patch(f"{_MOD}.write_marker", side_effect=write),
    ):
        first = await run_hashed_sync("u1", spec)
        again = await run_hashed_sync("u1", spec)

    assert (first, again) == (1, 0)
    assert len(marker_threads) == 3  # read + write, then the read that matches
    assert loop_thread not in marker_threads
