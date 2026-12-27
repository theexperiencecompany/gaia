"""A draft send as the user and the judge see it: the email its draft holds, never just the draft's id."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

from app.config.oauth_config import get_integration_by_tool_slug
from app.constants.log_tags import LogTag
from app.models.mail_models import DraftEmail
from app.services.hil.fingerprint import canonical_digest
from app.services.hil.held_mail import HELD_DRAFTS
from app.services.hil.intent import JudgedCall
from app.services.hil.prompts import JEV_DRAFT_SEND_DESCRIPTION, JEV_DRAFT_SENDER_UNKNOWN
from app.services.hil.utils import GatedCall
from shared.py.wide_events import log

#: The draft's fields an approval shows; the sender is the account, named in the sentence.
_SHOWN_DRAFT_FIELDS = frozenset({"to", "cc", "bcc", "subject", "body"})


@dataclass(frozen=True)
class SentDraft:
    """The draft a draft send would send, as the mail app holds it; None when it could not be read."""

    draft: DraftEmail | None


async def read_sent_draft(user_id: str, call: GatedCall) -> SentDraft | None:
    """Read the draft a draft send would send, once per gated call; None for any other call."""
    if call.name not in HELD_DRAFTS:
        return None
    try:
        return SentDraft(await read_draft(user_id, call))
    except Exception as e:  # a draft decides who the mail reaches: unread, the user is asked
        log.warning(
            f"{LogTag.HIL} draft unreadable; asking",
            tool_name=call.name,
            error=str(e),
            error_type=type(e).__name__,
        )
        return SentDraft(None)


async def read_draft(user_id: str, call: GatedCall) -> DraftEmail:
    """Return the draft a draft send names, as it is saved right now; raise when it cannot be read."""
    held = HELD_DRAFTS[call.name]
    return await held.read(user_id, held.named_in(call.args), account=call.account)


def _draft_fields(draft: DraftEmail) -> dict[str, object]:
    """Extract only the shown non-default draft fields used in both prompt and digest."""
    return cast(
        "dict[str, object]",
        draft.model_dump(include=set(_SHOWN_DRAFT_FIELDS), exclude_defaults=True),
    )


def shown_args(call: GatedCall, sent: SentDraft | None) -> Mapping[str, object]:
    """Return the arguments the user is asked about: a readable draft's email in place of its id."""
    if sent is None or sent.draft is None:
        return call.args
    return _draft_fields(sent.draft)


def draft_digest(draft: DraftEmail) -> str:
    """Canonical digest of the draft shown at approval time, its files included, to catch later edits."""
    shown = _draft_fields(draft)
    if draft.files:
        shown["files"] = [file.id for file in draft.files]
    if draft.pictures:
        shown["pictures"] = draft.pictures
    return canonical_digest(shown)


def draft_send_call(tool_name: str, draft: DraftEmail, summary: str) -> JudgedCall:
    """Judge the send on the draft's recipients and content; its thread's people are grounded.

    Shared by the gate and the hil-judge eval, so the eval judges the shape prod does.
    """
    app = get_integration_by_tool_slug(tool_name)
    return JudgedCall(
        tool_name=tool_name,
        description=JEV_DRAFT_SEND_DESCRIPTION.format(
            app=app.name if app is not None else tool_name,
            sender=draft.sender or JEV_DRAFT_SENDER_UNKNOWN,
        ),
        # The sender is the account, not a recipient, so it is never grounded as one.
        args={
            **draft.model_dump(
                exclude={"sender", "thread_participants", "thread_id", "files", "pictures"},
                exclude_defaults=True,
            ),
            **({"attachments": [file.name for file in draft.files]} if draft.files else {}),
        },
        summary=summary,
        grounded_targets=tuple(draft.thread_participants),
    )
