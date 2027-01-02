"""What releasing a live browser does, once, whoever releases it: its host, its last card, its history row and its event.

live.end_browser is the one caller: it takes the record, so exactly one release
runs per browser, and hands it here with why it ended and where its card goes.
"""

from __future__ import annotations

from dataclasses import dataclass
import time

from app.constants.browser import (
    BROWSER_END_OUTCOME,
    BROWSER_END_SUMMARY,
    BROWSER_OUTCOME_STATUS,
    BrowserEnd,
    BrowserSessionStatus,
)
from app.constants.log_tags import LogTag
from app.models.chat_models import SourceCategory
from app.schemas.browser import BrowserResultSnapshot
from app.services.analytics_service import capture
from app.services.browser.live_code import revoke_handoff_live_code
from app.services.browser.replay import create_replay_link
from app.services.browser.session import release_host_session
from app.services.browser.sinks import CardSink, card_entry
from app.services.browser.store import BrowserRecord
from app.services.browser.tasks import record_browser_task
from shared.py.analytics import UserId
from shared.py.analytics.catalog.browser import BrowserTaskFinished
from shared.py.wide_events import log


@dataclass(frozen=True)
class Ending:
    """Why a browser is released, and the one sentence its result card says."""

    end: BrowserEnd
    summary: str

    @classmethod
    def of(cls, end: BrowserEnd) -> Ending:
        """Return an ending the executor did not summarise, in its stock words."""
        return cls(end, BROWSER_END_SUMMARY[end])


async def finish(
    conversation_id: str, record: BrowserRecord, ending: Ending, show: CardSink
) -> None:
    """Release the host context (saving its logins), then show the result card, record the history row and the event."""
    if record.handoff is not None:
        await revoke_handoff_live_code(record.handoff.handoff_id)
    await release_host_session(record.host, record.user_id)
    outcome = BROWSER_END_OUTCOME[ending.end]
    status = BROWSER_OUTCOME_STATUS[outcome]
    # A paused job is not over: a recap of it now would be news the user has no use for.
    over = ending.end is not BrowserEnd.PAUSED
    result = BrowserResultSnapshot(
        session_id=record.host.session_id,
        status=status,
        success=status is BrowserSessionStatus.COMPLETED,
        summary=ending.summary,
        steps=record.steps,
        replay_url=await create_replay_link(record.host.session_id, record.frames)
        if over
        else None,
    )
    await show(card_entry(result), ending.summary)
    await record_browser_task(conversation_id, record, result, ending.end)
    log.info(
        f"{LogTag.BROWSER} Live browser released",
        browser={"session_id": record.host.session_id, "end": ending.end.value},
        steps=record.steps,
    )
    capture(
        UserId(record.user_id),
        BrowserTaskFinished(
            outcome=outcome.value,
            reason=ending.end.value,
            steps=record.steps,
            duration_ms=round((time.time() - record.opened_at) * 1000),
            source=SourceCategory.from_source(record.source).value if record.source else None,
        ),
    )
