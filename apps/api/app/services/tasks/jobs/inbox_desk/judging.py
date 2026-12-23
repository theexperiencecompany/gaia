"""What the email verdict says of the mail the desk read, so only what may need the user is read whole.

A verdict the gate asked for on arrival is reused; JEV is asked only about mail it never saw. A
message it gives no usable bucket for is left to the desk's own question.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass

from app.constants.desk_buckets import DeskBucket
from app.constants.hil import JevFailure
from app.models.composio_schemas.gmail import GmailMessageView
from app.services.hil.jev_client import jev_failure
from app.services.mail.email_verdict import ThreadFacts, email_verdict
from app.services.mail.mail_hints import mail_hints
from app.services.mail.thread_participation import user_wrote_in_thread
from app.services.triggers.gmail_signals import (
    GmailGateView,
    fetched_message_payload,
    gmail_gate_view,
)
from shared.py.wide_events import log


@dataclass(frozen=True, slots=True)
class Judged:
    """A message and its bucket; None when nothing settled it."""

    message: GmailMessageView
    bucket: DeskBucket | None


async def judged(
    user_id: str, account_id: str | None, messages: Sequence[GmailMessageView]
) -> list[Judged]:
    """Return the messages in order, each with its bucket.

    Junk whose words hint at something the user keeps (a lead, a payment) is not taken for junk.
    """

    async def _judge(message: GmailMessageView) -> Judged:
        bucket = await _bucket_of(user_id, account_id, message)
        return Judged(message, None if bucket is DeskBucket.JUNK and _hints(message) else bucket)

    return await asyncio.gather(*(_judge(each) for each in messages))


def _hints(message: GmailMessageView) -> bool:
    return bool(mail_hints(subject=message.subject, snippet=message.snippet, body=message.body))


async def _bucket_of(
    user_id: str, account_id: str | None, message: GmailMessageView
) -> DeskBucket | None:
    gate_view = gmail_gate_view(fetched_message_payload(message))
    if gate_view is None:
        return None
    try:
        verdict = await email_verdict(
            user_id,
            message.id,
            gate_view.as_email(),
            thread=await _thread_facts(user_id, account_id, message, gate_view),
            from_gaia=gate_view.from_gaia,
        )
    except Exception as e:
        # The one degradation a bucket has: the desk's own question judges the email.
        reason = jev_failure(e)
        if reason is not JevFailure.UNCONFIGURED:
            log.warning(
                "desk_bucket.jev_failed",
                reason=reason.value,
                error=str(e)[:300],
                error_type=type(e).__name__,
            )
        return None
    return verdict.bucket


async def _thread_facts(
    user_id: str, account_id: str | None, message: GmailMessageView, gate_view: GmailGateView
) -> ThreadFacts:
    """Read the thread as the arrival gate does.

    A message the signals cannot place counts as one the user wrote in; a failed read raises.
    """
    placed = gate_view.continues_thread
    wrote = placed is None or (
        placed
        and await user_wrote_in_thread(
            user_id, message.thread_id, message_id=message.id, account_id=account_id
        )
    )
    return ThreadFacts(user_wrote_in_thread=wrote, latest_from_other=gate_view.latest_from_other)
