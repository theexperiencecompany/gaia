"""A mail send as the user and the judge see it: with what its message id stands for, never just the id."""

from collections.abc import Mapping
from dataclasses import dataclass

from app.constants.hil import (
    GMAIL_FORWARD_TOOL,
    GMAIL_SEND_DRAFT_TOOL,
    OUTLOOK_FORWARD_TOOL,
    OUTLOOK_REPLY_TOOL,
    OUTLOOK_SEND_DRAFT_TOOL,
)
from app.constants.hil_descriptions import (
    ORIGINAL_ATTACHMENTS_KEY,
    ORIGINAL_SENDER_KEY,
    UNREAD_MAIL_KEY,
)
from app.constants.log_tags import LogTag
from app.models.integrations.gmail import GmailForwardArguments, GmailSendDraftArguments
from app.models.integrations.outlook import OutlookMessageArguments
from app.models.mail_models import DraftEmail, OriginalEmail
from app.services.hil.fingerprint import canonical_digest
from app.services.hil.intent import JudgedCall
from app.services.hil.prompts import JEV_DRAFT_SEND_DESCRIPTION, JEV_DRAFT_SENDER_UNKNOWN
from app.services.hil.utils import GatedCall
from app.services.mail.draft_reader import read_gmail_draft, read_gmail_original
from app.services.mail.outlook_reader import read_outlook_draft, read_outlook_original
from shared.py.wide_events import log

#: The tools that send a saved draft, and the app that holds it.
DRAFT_SEND_APPS = {GMAIL_SEND_DRAFT_TOOL: "Gmail", OUTLOOK_SEND_DRAFT_TOOL: "Outlook"}
_FORWARD_TOOLS = frozenset({GMAIL_FORWARD_TOOL, OUTLOOK_FORWARD_TOOL})

# Each stays under HIL_DESCRIPTION_VALUE_CHARS, so the card never folds it away.
_UNREAD_DRAFT = "GAIA couldn't read this draft, so who gets it and what it says are missing."
_UNREAD_FORWARD = "GAIA couldn't read the forwarded email, so its attachments are missing."
_UNREAD_REPLY = "GAIA couldn't read the email this answers, so who gets it is missing."

#: Read off the draft but not sent to anyone, so never shown as part of the email.
_CONTEXT_FIELDS = frozenset({"sender", "thread_participants"})
#: Compared between the approval and the send, but not readable on a card.
_UNSHOWN_FIELDS = frozenset({"html", "attachment_sizes", "attachment_versions"})


@dataclass(frozen=True)
class SentMail:
    """What a mail send delivers beyond its arguments, as the mailbox holds it.

    draft is a draft send's email and original the message a reply or forward acts on;
    unread is what the card says when neither could be read.
    """

    draft: DraftEmail | None = None
    original: OriginalEmail | None = None
    unread: str | None = None


async def read_sent_mail(user_id: str, call: GatedCall) -> SentMail | None:
    """Read what a mail send's id stands for, once per gated call; None when the arguments say it all."""
    if call.name in DRAFT_SEND_APPS:
        unread = _UNREAD_DRAFT
    elif call.name in _FORWARD_TOOLS:
        unread = _UNREAD_FORWARD
    elif call.name == OUTLOOK_REPLY_TOOL:
        unread = _UNREAD_REPLY
    else:
        return None
    try:
        if call.name in DRAFT_SEND_APPS:
            return SentMail(draft=await read_draft(user_id, call.name, call.args, call.account))
        return SentMail(original=await _read_original(user_id, call))
    except Exception as e:  # it decides who the mail reaches or what it carries: unread, GAIA asks
        log.warning(
            f"{LogTag.HIL} mail unreadable; asking",
            tool_name=call.name,
            error=str(e),
            error_type=type(e).__name__,
        )
        return SentMail(unread=unread)


async def read_draft(
    user_id: str, tool_name: str, args: Mapping[str, object], account: str | None
) -> DraftEmail:
    """Return the draft a draft send names, as its mailbox holds it now; raises when unreadable."""
    if tool_name == OUTLOOK_SEND_DRAFT_TOOL:
        return await read_outlook_draft(
            user_id, OutlookMessageArguments.model_validate(args), account=account
        )
    draft_id = GmailSendDraftArguments.model_validate(args).draft_id
    return await read_gmail_draft(user_id, draft_id, account=account)


async def _read_original(user_id: str, call: GatedCall) -> OriginalEmail:
    if call.name == GMAIL_FORWARD_TOOL:
        message_id = GmailForwardArguments.model_validate(call.args).message_id
        return await read_gmail_original(user_id, message_id, account=call.account)
    original = await read_outlook_original(
        user_id, OutlookMessageArguments.model_validate(call.args), account=call.account
    )
    if call.name == OUTLOOK_REPLY_TOOL and not original.reply_to:
        raise LookupError("The answered Outlook message names no sender")
    return original


def shown_args(call: GatedCall, sent: SentMail | None) -> Mapping[str, object]:
    """Return the arguments the user is asked about, with what the mailbox holds for them."""
    if sent is None:
        return call.args
    if sent.draft is not None:
        return _shown_fields(sent.draft)
    if sent.original is None:
        return {**call.args, UNREAD_MAIL_KEY: sent.unread}
    if call.name in _FORWARD_TOOLS:
        return {**call.args, ORIGINAL_ATTACHMENTS_KEY: sent.original.attachments}
    return {**call.args, ORIGINAL_SENDER_KEY: sent.original.reply_to}


def _shown_fields(draft: DraftEmail) -> dict[str, object]:
    shown: Mapping[str, object] = draft.model_dump(
        exclude={*_CONTEXT_FIELDS, *_UNSHOWN_FIELDS}, exclude_defaults=True
    )
    return dict(shown)


def draft_digest(draft: DraftEmail) -> str:
    """Canonical digest of everything the draft would send, to catch edits after approval."""
    return canonical_digest(draft.model_dump(exclude=set(_CONTEXT_FIELDS), exclude_defaults=True))


def draft_send_call(tool_name: str, draft: DraftEmail, summary: str) -> JudgedCall:
    """Judge the send on the draft's recipients and content; its thread's people are grounded.

    Shared by the gate and the hil-judge eval, so the eval judges the shape prod does.
    """
    return JudgedCall(
        tool_name=tool_name,
        description=JEV_DRAFT_SEND_DESCRIPTION.format(
            app=DRAFT_SEND_APPS[tool_name], sender=draft.sender or JEV_DRAFT_SENDER_UNKNOWN
        ),
        args=_shown_fields(draft),
        summary=summary,
        grounded_targets=tuple(draft.thread_participants),
    )
