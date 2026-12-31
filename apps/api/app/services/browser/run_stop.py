"""Where an executor run stops driving the browser: its user's site unreachable, or its time spent.

run_rules.py decides each rule; this releases the browser, pausing one that ran out of time so its
page and form are there to carry on from,
and returns the one message the run answers with in place of its model
(agents/middleware/browser_stop.py asks before every executor model call).
"""

from __future__ import annotations

import time

from app.constants.browser import (
    OUT_OF_TIME,
    OUT_OF_TIME_KEPT,
    OUT_OF_TIME_NOTHING_DONE,
    OUT_OF_TIME_STEPS_SHOWN,
    BrowserEnd,
)
from app.constants.log_tags import LogTag
from app.services.browser.ending import Ending
from app.services.browser.exceptions import BrowserUnavailableError
from app.services.browser.live import end_browser, pause_browser
from app.services.browser.run_rules import SECONDS_PER_MINUTE, out_of_time
from app.services.browser.sinks import stream_sink
from app.services.browser.store import BrowserRecord, chat_records
from shared.py.wide_events import log


def _done(record: BrowserRecord) -> str:
    """Say what the browser did: its last steps' captions."""
    captions = list(dict.fromkeys(frame.caption for frame in record.frames if frame.caption))
    return "; ".join(captions[-OUT_OF_TIME_STEPS_SHOWN:]) or OUT_OF_TIME_NOTHING_DONE


def _out_of_time_status(record: BrowserRecord, now: float) -> str:
    """Say what the browser did and that its task is not finished."""
    minutes = round((now - record.run.started_at) / SECONDS_PER_MINUTE)
    return OUT_OF_TIME.format(minutes=minutes, task=record.task, done=_done(record))


async def _pause_out_of_time(key: str, record: BrowserRecord, now: float) -> str:
    """Pause the browser where it is and say so; a page that no longer answers is gone, and only what was done is said."""
    status = _out_of_time_status(record, now)
    kept = Ending(BrowserEnd.OUT_OF_TIME, status + OUT_OF_TIME_KEPT)
    try:
        await pause_browser(key, record, kept, stream_sink())
    except BrowserUnavailableError as exc:
        log.warning(
            f"{LogTag.BROWSER} A run out of time could not keep its page",
            error_type=type(exc).__name__,
        )
        return status
    return kept.summary


async def stop_run(conversation_id: str, stream_id: str) -> str | None:
    """Release the first of the run's browsers it must stop driving, and return what the run answers; None to go on."""
    for key, record in (await chat_records(conversation_id)).items():
        if record.run.stream_id != stream_id:
            continue
        if (said := await _stopped(key, record)) is not None:
            return said
    return None


async def _stopped(key: str, record: BrowserRecord) -> str | None:
    if record.run.unreachable is not None:
        ending = Ending(BrowserEnd.UNREACHABLE, record.run.unreachable)
        await end_browser(key, ending, stream_sink())
        return ending.summary
    now = time.time()
    if out_of_time(record.run.started_at, now):
        return await _pause_out_of_time(key, record, now)
    return None
