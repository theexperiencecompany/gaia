"""A fix to LiveKit's thread executor that is in livekit-agents from 1.8.3 (livekit/agents#7226).

Delete it once the lock is there: 1.8.3 needs openai 2.50, which the API must be tested on first.
"""

from livekit.agents.ipc.job_thread_executor import ThreadJobExecutor

_run_until_thread_ends = ThreadJobExecutor._main_task


async def _main_task(self: ThreadJobExecutor) -> None:
    """Settle what aclose waits for once the thread has ended: its last messages may never be read."""
    await _run_until_thread_ends(self)
    for awaited in (self._shutdown_ack_fut, self._shutting_down_fut):
        if not awaited.done():
            awaited.set_result(None)


def apply() -> None:
    """Make an idle worker that is told to stop do so, instead of waiting for its thread forever."""
    ThreadJobExecutor._main_task = _main_task
