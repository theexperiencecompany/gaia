"""Where an executor run stops driving the browser: its user's site unreachable, or its time spent.

user_only.py decides each rule; this releases the browser through end_browser
and returns the one message the run answers with in place of its model
(agents/middleware/browser_stop.py asks before every executor model call).
"""

from __future__ import annotations

import time

from app.constants.browser_native import (
    OUT_OF_TIME,
    OUT_OF_TIME_NOTHING_DONE,
    OUT_OF_TIME_STEPS_SHOWN,
    BrowserEnd,
)
from app.services.browser.native.ending import Ending
from app.services.browser.native.live import end_browser
from app.services.browser.native.sinks import stream_sink
from app.services.browser.native.store import NativeBrowserRecord, load_record
from app.services.browser.native.user_only import out_of_time

_SECONDS_PER_MINUTE = 60


def _out_of_time_status(record: NativeBrowserRecord, now: float) -> str:
    """Say what the browser did (its last steps' captions) and that its task is not finished."""
    captions = list(dict.fromkeys(frame.caption for frame in record.frames if frame.caption))
    done = "; ".join(captions[-OUT_OF_TIME_STEPS_SHOWN:]) or OUT_OF_TIME_NOTHING_DONE
    minutes = round((now - record.run.started_at) / _SECONDS_PER_MINUTE)
    return OUT_OF_TIME.format(minutes=minutes, task=record.task, done=done)


def _ending(record: NativeBrowserRecord, now: float) -> Ending | None:
    if record.run.unreachable is not None:
        return Ending(BrowserEnd.UNREACHABLE, record.run.unreachable)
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
