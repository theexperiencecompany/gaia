"""What GAIA is told about the browsers open in a chat: one line each, with what it waits for."""

from __future__ import annotations

from app.agents.core.background.running_registry import RunningSubagents
from app.models.agent_models import RunningSubagent
from app.services.browser.drivers import is_by
from app.services.browser.names import named
from app.services.browser.paused import PausedBrowser, chat_paused
from app.services.browser.queued import chat_queued
from app.services.browser.store import BrowserRecord, StoppedStep, chat_records

_HEADER = "BROWSERS IN THIS CHAT (their pages and filled fields are kept):"
_QUEUED = "queued: it opens by itself when another browser is done"


def _stopped_at(stopped: StoppedStep) -> str:
    return (
        f"filled and stopped before a final step: {stopped.step.summary} "
        f"(refusal_id={stopped.refusal_id})"
    )


def _live_state(record: BrowserRecord, subagents: list[RunningSubagent]) -> str:
    if record.handoff is not None:
        return "the user has it: a step there is theirs to do"
    if any(is_by(record.run, subagent) for subagent in subagents):
        return "a subagent is working in it"
    if record.stopped is not None:
        return _stopped_at(record.stopped)
    return "open where the last run left it"


def _paused_state(paused: PausedBrowser) -> str:
    waits = _stopped_at(paused.stopped) if paused.stopped is not None else f"left on {paused.url}"
    return f"paused, reopens as it was; {waits}"


async def describe_chat_browsers(conversation_id: str) -> str:
    """List a conversation's live and paused browsers and queued browsers by name, task and state; empty when it has none."""
    subagents = await RunningSubagents(conversation_id).live()
    live = await chat_records(conversation_id)
    paused = await chat_paused(conversation_id)
    lines = [
        f"- {named(record.name)}: {record.task} | {_live_state(record, subagents)}"
        for record in live.values()
    ]
    lines += [
        f"- {named(browser.name)}: {browser.task} | {_paused_state(browser)}"
        for key, browser in paused.items()
        if key not in live
    ]
    lines += [
        f"- {named(browser.name)}: {browser.task} | {_QUEUED}"
        for browser in await chat_queued(conversation_id)
    ]
    return "\n".join([_HEADER, *lines]) if lines else ""
