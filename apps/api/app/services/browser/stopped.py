"""browser_submit's gate-computed arguments, read from the browser host's own record of the stop.

The kind (what the step commits: pay, delete, submit, ...), the step and the site come
from the host, never from the model; the gate asks by the kind and keys the user's
rules by it. A kind that cannot be read (no live browser, an unknown or user-only stop,
an error) is None, which asks every time: the gate fails closed.
"""

from __future__ import annotations

from collections.abc import Mapping

from app.constants.browser import (
    SUBMIT_COST_ARGUMENT,
    SUBMIT_KIND_ARGUMENT,
    SUBMIT_REFUSAL_ARGUMENT,
    SUBMIT_SESSION_ARGUMENT,
    SUBMIT_SITE_ARGUMENT,
    SUBMIT_STEP_ARGUMENT,
    IrreversibleKind,
)
from app.constants.log_tags import LogTag
from app.services.browser import host_client
from app.services.browser.step_cost import cost_on_page
from app.services.browser.store import load_record
from app.utils.sites import host_of
from shared.py.wide_events import log

NO_LIVE_BROWSER = "no live browser of this user's in the conversation"
_STAMPED = (
    SUBMIT_KIND_ARGUMENT,
    SUBMIT_STEP_ARGUMENT,
    SUBMIT_SITE_ARGUMENT,
    SUBMIT_SESSION_ARGUMENT,
    SUBMIT_COST_ARGUMENT,
)


async def submit_stamps(
    args: Mapping[str, object], user_id: str, conversation_id: str
) -> dict[str, object]:
    """Return the kind, step, site, session and cost of the stop browser_submit names; all None when unread."""
    try:
        record = await load_record(conversation_id)
        if record is None or record.user_id != user_id:
            raise LookupError(NO_LIVE_BROWSER)
        refusal = await host_client.read_refusal(record.host, str(args[SUBMIT_REFUSAL_ARGUMENT]))
    except Exception as exc:  # an approval gate must fail closed: an unread kind asks
        log.warning(
            f"{LogTag.HIL} browser_submit kind unread; the call asks",
            error=str(exc),
            error_type=type(exc).__name__,
        )
        unread: dict[str, object] = {}
        unread.update(dict.fromkeys(_STAMPED))
        return unread
    is_payment = refusal.final is IrreversibleKind.PAY
    cost = cost_on_page(args, refusal.summary, refusal.money) if is_payment else None
    return {
        SUBMIT_KIND_ARGUMENT: refusal.final.value if refusal.final else None,
        SUBMIT_STEP_ARGUMENT: refusal.summary,
        SUBMIT_SITE_ARGUMENT: host_of(refusal.url),
        SUBMIT_SESSION_ARGUMENT: record.host.session_id,
        SUBMIT_COST_ARGUMENT: cost.model_dump() if cost is not None else None,
    }
