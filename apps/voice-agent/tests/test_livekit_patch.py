"""A worker told to stop does, even when its thread exits before the monitor reads its last words."""

import asyncio

from livekit.agents.ipc.job_thread_executor import ThreadJobExecutor
import pytest


async def _entrypoint(_: object) -> None:
    """Never called: no job is given to the thread."""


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


def test_an_idle_thread_whose_last_words_arrive_after_exit_still_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: livekit-agents >=1.8.3 (livekit/agents#7226) drains the monitor after _join_fut."""
    orig_monitor = ThreadJobExecutor._monitor_task

    async def _reads_after_thread_exits(self: ThreadJobExecutor) -> None:
        # Force the exact race: _join_fut settles before _monitor_task reads ShutdownRequestAck/ShuttingDown.
        await self._join_fut
        await orig_monitor(self)

    monkeypatch.setattr(ThreadJobExecutor, "_monitor_task", _reads_after_thread_exits)

    asyncio.run(_open_and_close())
