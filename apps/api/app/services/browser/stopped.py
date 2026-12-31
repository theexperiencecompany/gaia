"""browser_submit's gate-computed arguments, read from the browser host's own record of the stop.

The kind (what the step commits: pay, delete, submit, ...), the step, the site and what the
form holds come from the page, never from the model; the gate asks by the kind and keys the
user's rules by it. They read the same from a browser paused since, so an approval given late
still stands. A kind that cannot be read (no such browser, an unknown or user-only stop,
an error) is None, which asks every time: the gate fails closed.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from app.browser_host.wire import FieldValue
from app.constants.browser import (
    BROWSER_ARGUMENT,
    SUBMIT_FILLED_ARGUMENT,
    SUBMIT_KIND_ARGUMENT,
    SUBMIT_REFUSAL_ARGUMENT,
    SUBMIT_SESSION_ARGUMENT,
    SUBMIT_SITE_ARGUMENT,
    SUBMIT_STEP_ARGUMENT,
)
from app.constants.log_tags import LogTag
from app.services.browser import host_client
from app.services.browser.live import filled_fields
from app.services.browser.names import browser_key
from app.services.browser.paused import load_paused
from app.services.browser.store import FinalStep, load_record
from app.utils.sites import host_of
from shared.py.wide_events import log

NO_LIVE_BROWSER = "no browser of this user's by that name in the conversation holds that stop"
_STAMPED = (
    SUBMIT_KIND_ARGUMENT,
    SUBMIT_STEP_ARGUMENT,
    SUBMIT_SITE_ARGUMENT,
    SUBMIT_FILLED_ARGUMENT,
    SUBMIT_SESSION_ARGUMENT,
)


async def submit_stamps(
    args: Mapping[str, object], user_id: str, conversation_id: str
) -> dict[str, object]:
    """Return the kind, step, site, filled fields and session of the stop browser_submit names; all None when unread."""
    name = args.get(BROWSER_ARGUMENT)
    key = browser_key(conversation_id, name if isinstance(name, str) else None)
    try:
        step, fields, session_id = await _stop(key, user_id, str(args[SUBMIT_REFUSAL_ARGUMENT]))
    except Exception as exc:  # an approval gate must fail closed: an unread kind asks
        log.warning(
            f"{LogTag.HIL} browser_submit kind unread; the call asks",
            error=str(exc),
            error_type=type(exc).__name__,
        )
        unread: dict[str, object] = {}
        unread.update(dict.fromkeys(_STAMPED))
        return unread
    return {
        SUBMIT_KIND_ARGUMENT: step.final.value if step.final else None,
        SUBMIT_STEP_ARGUMENT: step.summary,
        SUBMIT_SITE_ARGUMENT: step.site,
        SUBMIT_FILLED_ARGUMENT: _filled(fields),
        SUBMIT_SESSION_ARGUMENT: session_id,
    }


async def _stop(
    key: str, user_id: str, refusal_id: str
) -> tuple[FinalStep, Sequence[FieldValue], str]:
    """Return the stopped step, what the page's fields hold and the session that stopped it, live or paused."""
    record = await load_record(key)
    if record is not None and record.user_id == user_id:
        refusal = await host_client.read_refusal(record.host, refusal_id)
        step = FinalStep(final=refusal.final, summary=refusal.summary, site=host_of(refusal.url))
        return step, await filled_fields(key, record), record.host.session_id
    paused = await load_paused(key)
    if paused is None or paused.user_id != user_id or paused.stopped is None:
        raise LookupError(NO_LIVE_BROWSER)
    if paused.stopped.refusal_id != refusal_id:
        raise LookupError(NO_LIVE_BROWSER)
    return paused.stopped.step, paused.fields, paused.stopped.session_id


def _filled(fields: Sequence[FieldValue]) -> str | None:
    """Say what a form holds, one field a line; None when it holds nothing."""
    return "\n".join(f"{field.label}: {field.value}" for field in fields) or None
