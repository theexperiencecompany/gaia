"""A worker told to stop does, whichever of its thread's end and last words LiveKit notices first."""

import asyncio

from livekit.agents.ipc.job_thread_executor import ThreadJobExecutor
import pytest
from src import livekit_patch


async def _entrypoint(_: object) -> None:
    """Never called: no job is given to the thread."""


async def _never_reads(_: ThreadJobExecutor) -> None:
    await asyncio.Event().wait()


async def _open_and_close() -> None:
    executor = ThreadJobExecutor(
        initialize_process_fnc=lambda _: None,
        job_entrypoint_fnc=_entrypoint,
        session_end_fnc=None,
        simulation_end_fnc=None,
        inference_executor=None,
        initialize_timeout=5,
        close_timeout=1,
        session_end_timeout=1,
        ping_interval=2.5,
        high_ping_threshold=0.5,
        http_proxy=None,
        loop=asyncio.get_running_loop(),
    )
    await executor.start()
    await executor.initialize()
    await asyncio.wait_for(executor.aclose(), timeout=5)


def test_an_idle_thread_whose_last_words_go_unread_still_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: most deploys left the old voice worker running for an hour."""
    # Undone after the test, with what apply replaces.
    monkeypatch.setattr(ThreadJobExecutor, "_main_task", ThreadJobExecutor._main_task)
    # What the race comes to: the thread ends before anything it sent is read.
    monkeypatch.setattr(ThreadJobExecutor, "_monitor_task", _never_reads)
    livekit_patch.apply()

    asyncio.run(_open_and_close())
