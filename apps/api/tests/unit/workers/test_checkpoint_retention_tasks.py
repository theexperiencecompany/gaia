"""The stale-spawn sweep: age from uuid6 checkpoint ids, prefix selection, caps.

Spawn threads embed a LIVE conversation's uuid, so the orphan sweep can never
reclaim them — this third phase is their only collector. Its two sharp edges are
pinned here: the age comes from decoding the uuid6 checkpoint id (there is no
timestamp column), and the spawn_ prefix contains _, a LIKE wildcard
that must be escaped or spawnXanything matches too.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, patch

from langgraph.checkpoint.base.id import uuid6
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg_pool import AsyncConnectionPool
import pytest

from app.workers.tasks import checkpoint_retention_tasks as tasks
from app.workers.tasks.checkpoint_retention_tasks import (
    _checkpoint_written_at,
    _first_checkpoint_id_at,
    prune_checkpoint_versions,
    sweep_stale_spawn_threads,
)
from tests.helpers import unchecked, uuid6_aged


class FakeCursor:
    def __init__(self, rows: list[tuple[str, str]]) -> None:
        self.rows = rows
        self.executed: list[tuple[str, Any]] = []

    async def __aenter__(self) -> "FakeCursor":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def execute(self, sql: str, params: Any = None) -> None:
        self.executed.append((sql, params))

    async def fetchall(self) -> list[tuple[str, str]]:
        return self.rows


class FakeConnection:
    def __init__(self, cursor: FakeCursor) -> None:
        self._cursor = cursor

    async def __aenter__(self) -> "FakeConnection":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    def cursor(self) -> FakeCursor:
        return self._cursor


class FakePool:
    def __init__(self, cursor: FakeCursor) -> None:
        self._cursor = cursor

    def connection(self) -> FakeConnection:
        return FakeConnection(self._cursor)


class FakeCheckpointer:
    def __init__(self) -> None:
        self.deleted: list[str] = []

    async def adelete_thread(self, thread_id: str) -> None:
        self.deleted.append(thread_id)


def _as_pool(pool: FakePool) -> AsyncConnectionPool:
    """Hand the sweep its fake pool: it only ever calls connection()."""
    return cast(AsyncConnectionPool, pool)


def _as_saver(checkpointer: FakeCheckpointer) -> AsyncPostgresSaver:
    """Hand the sweep its fake saver: it only ever calls adelete_thread()."""
    return cast(AsyncPostgresSaver, checkpointer)


class TestCheckpointWrittenAt:
    def test_a_real_uuid6_decodes_to_its_mint_time(self) -> None:
        # The saver's own generator, not a hand-rolled id — if LangGraph ever
        # changes the id scheme, this is the test that must notice.
        written = _checkpoint_written_at(str(uuid6(clock_seq=1)))

        assert written is not None
        assert abs((datetime.now(UTC) - written).total_seconds()) < 60

    def test_ids_that_carry_no_timestamp_read_as_unknown_not_a_wrong_date(self) -> None:
        assert _checkpoint_written_at("7c9e6679-7425-40de-944b-e07fc1f90ae7") is None  # uuid4
        assert _checkpoint_written_at("not-a-uuid") is None
        assert _checkpoint_written_at(unchecked(None)) is None


class TestFirstCheckpointIdAt:
    def test_ids_minted_before_the_moment_sort_below_it_and_later_ones_do_not(self) -> None:
        now = datetime.now(UTC)
        minted = str(uuid6(clock_seq=1))

        assert _first_checkpoint_id_at(now - timedelta(milliseconds=50)) <= minted
        assert minted < _first_checkpoint_id_at(now + timedelta(minutes=1))

    def test_it_is_the_id_of_that_very_microsecond(self) -> None:
        moment = datetime(2026, 12, 20, 4, 30, 1, 234567, tzinfo=UTC)

        assert (
            _checkpoint_written_at(f"{_first_checkpoint_id_at(moment)}-8000-000000000000") == moment
        )


class TestSweepStaleSpawnThreads:
    async def test_deletes_only_threads_older_than_the_retention_window(self) -> None:
        cursor = FakeCursor(
            [
                ("spawn_conv1_old", uuid6_aged(30)),
                ("spawn_conv2_just_stale", uuid6_aged(8)),
                ("spawn_conv3_fresh", uuid6_aged(0)),
                ("spawn_conv4_unreadable", "not-a-uuid"),
            ]
        )
        checkpointer = FakeCheckpointer()

        result = await sweep_stale_spawn_threads(
            _as_pool(FakePool(cursor)), _as_saver(checkpointer)
        )

        assert sorted(checkpointer.deleted) == ["spawn_conv1_old", "spawn_conv2_just_stale"]
        assert result == {"spawn_threads_total": 4, "spawn_threads_deleted": 2}

    async def test_the_like_pattern_escapes_the_underscore_wildcard(self) -> None:
        # Without ESCAPE, `spawn_%` also matches `spawnX...` — `_` is a wildcard.
        cursor = FakeCursor([])

        await sweep_stale_spawn_threads(_as_pool(FakePool(cursor)), _as_saver(FakeCheckpointer()))

        sql, params = cursor.executed[0]
        assert "ESCAPE" in sql
        assert params == ("spawn!_%",)

    async def test_deletions_per_run_are_capped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(tasks, "CHECKPOINT_SPAWN_SWEEP_MAX_THREADS", 1)
        cursor = FakeCursor([("spawn_a_1", uuid6_aged(30)), ("spawn_b_2", uuid6_aged(30))])
        checkpointer = FakeCheckpointer()

        result = await sweep_stale_spawn_threads(
            _as_pool(FakePool(cursor)), _as_saver(checkpointer)
        )

        assert len(checkpointer.deleted) == 1
        assert result["spawn_threads_deleted"] == 1


class TestNightlyJobComposition:
    async def test_the_nightly_job_runs_every_phase(self) -> None:
        # The cron table wires the job; this pins that the job itself still calls
        # every phase — the stale-spawn sweep has no other trigger.
        pool, checkpointer = object(), object()
        manager = SimpleNamespace(get_pool=lambda: pool, get_checkpointer=lambda: checkpointer)
        orphan = AsyncMock(
            return_value={
                "threads_total": 5,
                "orphan_threads_deleted": 1,
                "orphan_checkpoints_deleted": 3,
            }
        )
        spawn = AsyncMock(return_value={"spawn_threads_total": 4, "spawn_threads_deleted": 2})
        prune = AsyncMock(
            return_value={
                "threads_pruned": 6,
                "checkpoints_deleted": 7,
                "writes_deleted": 0,
                "blobs_deleted": 0,
                "bytes_estimate": 8,
            }
        )

        strip = AsyncMock(
            return_value={"stripped_writes": 9, "stripped_blobs": 10, "stripped_bytes": 11}
        )

        with (
            patch.object(tasks, "get_checkpointer_manager", AsyncMock(return_value=manager)),
            patch.object(tasks, "sweep_orphan_threads", orphan),
            patch.object(tasks, "sweep_stale_spawn_threads", spawn),
            patch.object(tasks, "prune_thread_versions", prune),
            patch.object(tasks, "strip_superseded_state", strip),
        ):
            summary = await prune_checkpoint_versions({})

        orphan.assert_awaited_once_with(pool, checkpointer)
        spawn.assert_awaited_once_with(pool, checkpointer)
        prune.assert_awaited_once_with(pool)
        strip.assert_awaited_once_with(pool)
        assert "stale_spawns=2" in summary
        assert "bytes_estimate=19" in summary
