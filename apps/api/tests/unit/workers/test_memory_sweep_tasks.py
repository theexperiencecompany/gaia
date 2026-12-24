"""Unit tests for the nightly memory expiry sweep ARQ task."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.memory import EXPIRY_REPAIR_CONCURRENCY
from app.db import memory_patterns
from app.memory import pg_store
from app.memory.pg_store.memories import SweptMemory
from app.workers.tasks import memory_sweep_tasks


@pytest.mark.unit
class TestSweepExpiredMemoriesTask:
    @staticmethod
    def _patches(swept: list[SweptMemory]) -> dict[str, AsyncMock | MagicMock]:
        return {
            "backfill": AsyncMock(return_value=0),
            "overdue": AsyncMock(return_value=0),
            "merge": AsyncMock(return_value=[]),
            "unsupported": AsyncMock(return_value=[]),
            "sweep": AsyncMock(return_value=swept),
            "count": AsyncMock(return_value=3),
            "set_count": AsyncMock(return_value=None),
            "render": AsyncMock(return_value=None),
            "invalidate": AsyncMock(return_value=None),
            "log": MagicMock(),
        }

    @staticmethod
    async def _run_with(mocks: dict[str, AsyncMock | MagicMock]) -> str:
        with (
            patch.object(pg_store, "backfill_agenda_expiry", mocks["backfill"]),
            patch.object(pg_store, "expire_overdue_agenda", mocks["overdue"]),
            patch.object(pg_store, "sweep_expired_memories", mocks["sweep"]),
            patch.object(pg_store, "merge_identical_memories", mocks["merge"]),
            patch.object(memory_patterns, "forget_unsupported_patterns", mocks["unsupported"]),
            patch.object(pg_store, "count_live_memories", mocks["count"]),
            patch.object(memory_sweep_tasks, "set_cached_live_count", mocks["set_count"]),
            patch.object(memory_sweep_tasks, "render_agenda_document", mocks["render"]),
            patch.object(memory_sweep_tasks, "invalidate_user_memory_caches", mocks["invalidate"]),
            patch.object(memory_sweep_tasks, "log", mocks["log"]),
        ):
            return await memory_sweep_tasks.sweep_expired_memories({})

    async def _run(self, swept: list[SweptMemory]) -> dict[str, AsyncMock | MagicMock]:
        mocks = self._patches(swept)
        await self._run_with(mocks)
        return mocks

    async def test_legacy_agenda_rows_get_an_expiry_before_the_sweep(self) -> None:
        """Regression: 152 of 157 live agenda rows had no forget_after; the task must stamp expiry before sweeping."""
        order: list[str] = []
        mocks = self._patches(swept=[])

        def backfill() -> None:
            order.append("backfill")

        def sweep() -> list[SweptMemory]:
            order.append("sweep")
            return []

        def overdue() -> int:
            order.append("overdue")
            return 0

        mocks["overdue"].side_effect = overdue
        mocks["backfill"].side_effect = backfill
        mocks["sweep"].side_effect = sweep
        await self._run_with(mocks)

        assert order == ["backfill", "overdue", "sweep"]

    async def test_summary_reaches_the_wide_event_and_the_return_value(self) -> None:
        """The outcome is reported twice (wide event and ARQ result), and both must carry the real counts."""
        mocks = self._patches(
            swept=[
                SweptMemory(user_id="u1", memory_id="m1"),
                SweptMemory(user_id="u2", memory_id="m2"),
                SweptMemory(user_id="u1", memory_id="m3"),
            ]
        )
        mocks["overdue"].return_value = 4
        mocks["merge"].return_value = [SweptMemory(user_id="u3", memory_id="m4")]
        result = await self._run_with(mocks)

        assert result == "expired=3 users=3"
        mocks["log"].set.assert_called_once_with(
            memory_sweep={
                "memories_expired": 3,
                "duplicates_merged": 1,
                "agenda_items_redated": 4,
                "users_repaired": 3,
            }
        )

    async def test_a_user_whose_duplicates_were_merged_is_repaired_too(self) -> None:
        mocks = self._patches(swept=[])
        mocks["merge"].return_value = [SweptMemory(user_id="u9", memory_id="m1")]
        await self._run_with(mocks)
        mocks["render"].assert_awaited_once_with("u9")

    async def test_each_affected_user_s_views_are_repaired(self) -> None:
        mocks = await self._run(
            swept=[
                SweptMemory(user_id="u1", memory_id="m1"),
                SweptMemory(user_id="u2", memory_id="m2"),
                SweptMemory(user_id="u1", memory_id="m3"),
            ]
        )

        for seam in ("render", "invalidate"):
            assert sorted(call.args for call in mocks[seam].await_args_list) == [("u1",), ("u2",)]
        assert sorted(call.args for call in mocks["count"].await_args_list) == [("u1",), ("u2",)]
        assert sorted(call.args for call in mocks["set_count"].await_args_list) == [
            ("u1", 3),
            ("u2", 3),
        ]

    async def test_users_are_repaired_concurrently_up_to_the_bound(self) -> None:
        mocks = self._patches(
            swept=[SweptMemory(user_id=f"u{n}", memory_id=f"m{n}") for n in range(20)]
        )
        running = peak = 0

        async def render(_user_id: str) -> None:
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0)
            running -= 1

        mocks["render"].side_effect = render
        await self._run_with(mocks)

        assert 1 < peak <= EXPIRY_REPAIR_CONCURRENCY
        assert mocks["render"].await_count == 20
