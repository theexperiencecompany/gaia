"""spawn_background_task: a detached task's failure is never lost.

Nobody awaits a fire-and-forget task, so an exception it raises has nowhere to
go; the helper's own done-callback is the one place it can be seen. These pin
that every caller gets that event, and that cancellation stays a clean exit.
"""

import asyncio
import contextlib
from unittest.mock import patch

import pytest

from app.utils import background_tasks
from app.utils.background_tasks import IfCut, drain_background_tasks, spawn_background_task
from shared.py.wide_events import log, spawn_logged_task, wide_task
from tests._harness.waits import never, quiet
from tests.helpers import WideEventRecorder, captured_wide_event


class _HeartbeatLost(RuntimeError):
    pass


async def _fails() -> None:
    raise _HeartbeatLost("redis went away")


async def _finishes() -> str:
    return "ok"


async def _settle(task: asyncio.Task[object]) -> None:
    """Let the task end and its done-callbacks run, without re-raising its outcome."""
    await asyncio.wait({task})
    await asyncio.sleep(0)


def _background_events(recorder: WideEventRecorder) -> list[dict[str, object]]:
    return [event for event in recorder.events if event["_message"] == "background_task"]


class TestSpawnBackgroundTaskFailureEvent:
    async def test_a_raised_exception_emits_a_failed_event_with_the_task_name_and_error_type(
        self,
    ) -> None:
        recorder = WideEventRecorder()
        with patch("shared.py.wide_events._loguru", recorder):
            async with wide_task("spawner"):
                trace_id = log.get_trace_id()
                task = spawn_background_task(
                    _fails(), name="browser_job_heartbeat", if_cut=IfCut.LOST
                )
            await _settle(task)

        [event] = _background_events(recorder)
        assert event["task"] == "browser_job_heartbeat"
        assert event["outcome"] == "failed"
        assert event["reason"] == "unhandled_exception"
        assert event["error_type"] == "_HeartbeatLost"
        assert event["error"] == "redis went away"
        assert event["trace_id"] == trace_id

    async def test_an_unnamed_task_is_named_after_its_coroutine(self) -> None:
        recorder = WideEventRecorder()
        with patch("shared.py.wide_events._loguru", recorder):
            task = spawn_background_task(_fails(), if_cut=IfCut.LOST)
            await _settle(task)

        [event] = _background_events(recorder)
        assert event["task"] == "_fails"

    async def test_a_cancelled_task_emits_nothing_and_stays_cancelled(self) -> None:
        recorder = WideEventRecorder()
        with patch("shared.py.wide_events._loguru", recorder):
            task = spawn_background_task(never(), name="keepalive", if_cut=IfCut.LOST)
            await asyncio.sleep(0)
            task.cancel()
            await _settle(task)

        assert task.cancelled()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert _background_events(recorder) == []

    async def test_a_task_that_finishes_emits_nothing(self) -> None:
        recorder = WideEventRecorder()
        with patch("shared.py.wide_events._loguru", recorder):
            task = spawn_background_task(_finishes(), name="touch", if_cut=IfCut.LOST)
            await _settle(task)

        assert task.result() == "ok"
        assert _background_events(recorder) == []

    async def test_the_callers_own_on_done_still_runs(self) -> None:
        seen: list[bool] = []
        with patch("shared.py.wide_events._loguru", WideEventRecorder()):
            task = spawn_background_task(
                _fails(), name="stream", on_done=lambda t: seen.append(t.done()), if_cut=IfCut.LOST
            )
            await _settle(task)

        assert seen == [True]


class TestDrainBackgroundTasks:
    @pytest.fixture(autouse=True)
    def _only_this_tests_tasks(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(background_tasks, "_background_tasks", set())

    async def test_a_running_task_and_the_one_it_starts_both_finish(self) -> None:
        saved: list[str] = []

        async def follow_up() -> None:
            await quiet()
            saved.append("follow-up")

        async def store_memory() -> None:
            await quiet()
            saved.append("memory")
            spawn_background_task(follow_up(), if_cut=IfCut.LOST)

        spawn_background_task(store_memory(), if_cut=IfCut.LOST)

        assert await drain_background_tasks(5) == 0
        assert saved == ["memory", "follow-up"]

    async def test_a_task_past_the_grace_is_cancelled_and_cleans_up_first(self) -> None:
        cleaned: list[str] = []

        async def long_run() -> None:
            try:
                await never()
            finally:
                await quiet()
                cleaned.append("released")

        task = spawn_background_task(long_run(), name="long_run", if_cut=IfCut.LOST)
        async with captured_wide_event() as event:
            assert await drain_background_tasks(0.02) == 1

        assert task.cancelled()
        assert cleaned == ["released"]
        [warning] = event["warnings"]
        assert warning["msg"] == "background tasks cut off by the shutdown"
        assert warning["tasks"] == ["long_run"]

    async def test_logged_work_a_finished_task_left_behind_is_waited_for_too(self) -> None:
        """An MCP connect ends once it spawned the task that saves the tools it found."""
        saved: list[str] = []

        async def post_connect() -> None:
            await quiet()
            saved.append("tools")

        async def connect() -> None:
            spawn_logged_task("mcp_post_connect", post_connect())

        spawn_background_task(connect(), if_cut=IfCut.LOST)

        assert await drain_background_tasks(5) == 0
        assert saved == ["tools"]

    async def test_logged_work_past_the_grace_is_cut_off_by_name(self) -> None:
        task = spawn_logged_task("canvas_reindex", never())
        async with captured_wide_event() as event:
            assert await drain_background_tasks(0.02) == 1

        assert task.cancelled()
        [warning] = event["warnings"]
        assert warning["tasks"] == ["canvas_reindex"]

    async def test_an_endless_task_is_neither_waited_for_nor_cancelled(self) -> None:
        heartbeat = spawn_background_task(never(), if_cut=IfCut.ENDLESS)

        async with asyncio.timeout(1):
            assert await drain_background_tasks(30) == 0

        assert not heartbeat.done()
        heartbeat.cancel()

    async def test_a_task_that_ignores_its_cancel_does_not_hold_the_shutdown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(background_tasks, "BACKGROUND_CANCEL_SECONDS", 0.02)
        release = asyncio.Event()

        async def stubborn() -> None:
            while not release.is_set():
                with contextlib.suppress(asyncio.CancelledError):
                    await release.wait()

        task = spawn_background_task(stubborn(), if_cut=IfCut.LOST)
        await asyncio.sleep(0)
        try:
            async with asyncio.timeout(1):
                assert await drain_background_tasks(0) == 1
        finally:
            # Left ignoring its cancel, it would hang the test loop's own close.
            release.set()
            await task

    async def test_other_work_named_for_the_drain_is_waited_for_then_cut_off(self) -> None:
        """A queue job is no background task, yet a shutdown must not end under it."""
        job = asyncio.create_task(never())
        order: list[str] = []
        job.add_done_callback(lambda _: order.append("job ended"))

        cut = await drain_background_tasks(
            0.02,
            also=lambda: set() if job.done() else {job},
            before_cut=lambda: order.append("before the cut"),
        )

        assert cut == 1
        assert job.cancelled()
        assert order == ["before the cut", "job ended"]

    async def test_nothing_running_returns_at_once(self) -> None:
        async with captured_wide_event() as event:
            assert await drain_background_tasks(5) == 0
        assert "warnings" not in event
