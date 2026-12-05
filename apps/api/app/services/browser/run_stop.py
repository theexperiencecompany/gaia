"""Where an executor run stops driving the browser: its user's site unreachable, its time spent, or going in circles.

run_rules.py decides each rule; this releases the browser through end_browser
and returns the one message the run answers with in place of its model
(agents/middleware/browser_stop.py asks before every executor model call).
"""

from __future__ import annotations

import time

from app.constants.browser import (
    GOING_IN_CIRCLES_ENDED,
    OUT_OF_TIME,
    OUT_OF_TIME_NOTHING_DONE,
    OUT_OF_TIME_STEPS_SHOWN,
    PAGE_STATE_REVISITS,
    BrowserEnd,
)
from app.services.browser.ending import Ending
from app.services.browser.live import end_browser
from app.services.browser.run_rules import out_of_time
from app.services.browser.sinks import stream_sink
from app.services.browser.store import BrowserRecord, load_record

_SECONDS_PER_MINUTE = 60


def _done(record: BrowserRecord) -> str:
    """Say what the browser did: its last steps' captions."""
    captions = list(dict.fromkeys(frame.caption for frame in record.frames if frame.caption))
    return "; ".join(captions[-OUT_OF_TIME_STEPS_SHOWN:]) or OUT_OF_TIME_NOTHING_DONE


def _out_of_time_status(record: BrowserRecord, now: float) -> str:
    """Say what the browser did and that its task is not finished."""
    minutes = round((now - record.run.started_at) / _SECONDS_PER_MINUTE)
    return OUT_OF_TIME.format(minutes=minutes, task=record.task, done=_done(record))


def _ending(record: BrowserRecord, now: float) -> Ending | None:
    if record.run.unreachable is not None:
        return Ending(BrowserEnd.UNREACHABLE, record.run.unreachable)
    if record.run.went_in_circles:
        stuck = GOING_IN_CIRCLES_ENDED.format(
            page=record.task, count=PAGE_STATE_REVISITS, done=_done(record)
        )
        return Ending(BrowserEnd.GOING_IN_CIRCLES, stuck)
    if out_of_time(record.run.started_at, now):
        return Ending(BrowserEnd.OUT_OF_TIME, _out_of_time_status(record, now))
    return None


async def stop_run(conversation_id: str, stream_id: str) -> str | None:
    """Release the conversation's browser when this run must stop driving it, and return what the run answers; None to go on."""
    record = await load_record(conversation_id)
    if record is None or record.run.stream_id != stream_id:
        return None
    ending = _ending(record, time.time())
    if ending is None:
        return None
    await end_browser(conversation_id, ending, stream_sink())
    return ending.summary
