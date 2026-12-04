"""Where a live browser's card goes: the executor run's stream, the work it ended, or a notice in the chat.

A step card always rides the running tool call's stream. A browser's last card
may be shown with no tool call running: the run's end shows it in that work's
own record, so it folds into the work's reply beside the steps; an idle expiry
or a Stop between runs logs it as a notice.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
import uuid

from app.constants.browser import BROWSER_TASK_EVENT
from app.constants.browser_native import BROWSER_NATIVE_NOTICE_ORIGIN
from app.models.agent_models import current_stream_writer
from app.models.conversation_log_models import Notice
from app.models.tool_card_registry import tool_card_data
from app.schemas.browser import BrowserCardSnapshot
from app.services.conversation.log import accept
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.work_deltas import WorkDeltas
from shared.py.conversation_wire import ToolDataEntry

#: Show one card, with the words a notice carrying it says.
CardSink = Callable[[ToolDataEntry, str], Awaitable[None]]


def card_entry(card: BrowserCardSnapshot) -> ToolDataEntry:
    """Wrap a browser card as the browser_task_data entry every surface renders."""
    return ToolDataEntry(
        tool_name=BROWSER_TASK_EVENT,
        data=tool_card_data(BROWSER_TASK_EVENT, card),
        timestamp=datetime.now(UTC).isoformat(),
    )


def stream_sink() -> CardSink:
    """Show a card on the running tool call's stream."""
    writer = current_stream_writer()

    async def show(entry: ToolDataEntry, words: str) -> None:
        del words  # the run's own reply says what happened
        writer({"tool_data": entry})

    return show


def work_sink(conversation_id: str, task_id: str) -> CardSink:
    """Record a card in the work's own cards, which its WorkFinished folds into the reply."""

    async def show(entry: ToolDataEntry, words: str) -> None:
        del words  # the work's reply says what happened
        deltas = WorkDeltas(conversation_id, task_id)
        deltas({"tool_data": entry})
        await deltas.drain()

    return show


def ended_work_sink(conversation_id: str, user_id: str, task_id: str | None) -> CardSink:
    """Show the card of work that ended: in that work's own cards when it is a task, else as a notice."""
    return work_sink(conversation_id, task_id) if task_id else notice_sink(conversation_id, user_id)


def notice_sink(conversation_id: str, user_id: str) -> CardSink:
    """Log a card as a notice in the conversation, saying words, when no run is there to show it."""

    async def show(entry: ToolDataEntry, words: str) -> None:
        notice = Notice(
            id=f"{BROWSER_NATIVE_NOTICE_ORIGIN}:{uuid.uuid4().hex}",
            text=words,
            origin=BROWSER_NATIVE_NOTICE_ORIGIN,
            tool_data=(entry,),
        )
        await accept(runtime_ports(), conversation_id, user_id, notice)

    return show
