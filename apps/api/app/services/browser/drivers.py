"""Which of a chat's running subagents drives a browser."""

from __future__ import annotations

from app.agents.core.background.running_registry import RunningSubagents
from app.models.agent_models import RunningSubagent
from app.services.browser.store import BrowserRun


def is_by(run: BrowserRun, subagent: RunningSubagent) -> bool:
    """Whether the run on a browser is this subagent's: by its thread, which it shares with no other run."""
    if run.subagent_thread_id is not None:
        return subagent.subagent_thread_id == run.subagent_thread_id
    return run.stream_id is not None and subagent.stream_id == run.stream_id


async def subagent_at_work(conversation_id: str, run: BrowserRun) -> bool:
    """Whether the run on a browser is a subagent's that still runs."""
    live = await RunningSubagents(conversation_id).live()
    return any(is_by(run, subagent) for subagent in live)
