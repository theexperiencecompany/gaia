"""What a step the browser host's gate stopped commits, read from the host's own record of the stop."""

from __future__ import annotations

from dataclasses import dataclass

from app.browser_host.sandbox_wire import RefusalKind
from app.constants.browser import IrreversibleKind
from app.services.browser import host_client
from app.services.browser.store import load_record
from app.utils.sites import host_of

NO_LIVE_BROWSER = "no live browser of this user's in the conversation"


@dataclass(frozen=True, slots=True)
class StoppedStep:
    """The step a refusal stopped, as the user is asked about it."""

    #: What it commits; None when it cannot be read (user-only, or held JavaScript not yet judged).
    kind: IrreversibleKind | None
    #: The step in the user's words: the host's summary, or the judge's for held JavaScript.
    step: str
    site: str
    session_id: str


async def stopped_step(user_id: str, conversation_id: str, refusal_id: str) -> StoppedStep:
    """Read the step refusal_id stopped on this user's live browser; LookupError when there is none."""
    record = await load_record(conversation_id)
    if record is None or record.user_id != user_id:
        raise LookupError(NO_LIVE_BROWSER)
    refusal = await host_client.read_refusal(record.host, refusal_id)
    kind: IrreversibleKind | None = None
    step = refusal.summary
    if refusal.kind is RefusalKind.NEEDS_APPROVAL and refusal.category:
        kind = IrreversibleKind(refusal.category)
    elif refusal.kind is RefusalKind.NEEDS_CHECK and refusal_id in record.judged:
        judged = record.judged[refusal_id]
        kind, step = judged.kind, judged.step
    return StoppedStep(
        kind=kind, step=step, site=host_of(refusal.url), session_id=record.host.session_id
    )
