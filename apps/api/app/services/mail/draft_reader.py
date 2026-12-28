"""Read a Gmail message as the email a send would deliver, from the account that would send it."""

from app.agents.templates.mail_templates import draft_email, message_parties
from app.constants.hil import GMAIL_SEND_DRAFT_TOOL
from app.models.integrations.gmail import GmailDraftDetailData, GmailThreadData
from app.models.integrations.gmail_messages import RelayedGmailMessage
from app.models.mail_models import DraftEmail, OriginalEmail
from app.services.composio.custom_tools.gmail_constants import (
    GMAIL_API_BASE,
    GMAIL_DRAFT_LABEL,
    GMAIL_FORMAT_FULL,
    GMAIL_FORMAT_METADATA,
    GMAIL_TOOLKIT,
)
from app.services.composio.proxy_client import ProxyRequest, proxy_request
from app.services.mail.mailbox import path_segment, sending_mailbox

# Only who each message is between: the thread read costs headers, never bodies.
_PARTY_HEADERS = ("From", "To", "Cc")


async def read_gmail_draft(user_id: str, draft_id: str, *, account: str | None) -> DraftEmail:
    """Return the draft as Gmail holds it now, with the people already on its thread.

    account names the sending account, None its primary. Raises LookupError for an
    account the user never connected or a draft with no message, and the proxy's own
    error when Gmail cannot read either.
    """
    with await sending_mailbox(user_id, GMAIL_SEND_DRAFT_TOOL, account):
        draft = GmailDraftDetailData.model_validate(
            await _gmail_get(user_id, f"drafts/{path_segment(draft_id)}", GMAIL_FORMAT_FULL)
        )
        if draft.message is None:
            raise LookupError(f"Gmail returned draft {draft_id} without its message")
        thread_id = draft.message.thread_id
        thread = (
            GmailThreadData.model_validate(
                await _gmail_get(
                    user_id, f"threads/{path_segment(thread_id)}", GMAIL_FORMAT_METADATA
                )
            )
            if thread_id
            else GmailThreadData()
        )
    return draft_email(draft.message, _participants(thread))


async def read_gmail_original(
    user_id: str, message_id: str, *, account: str | None
) -> OriginalEmail:
    """Return what the message a forward acts on adds to it; raises when Gmail cannot read it."""
    with await sending_mailbox(user_id, GMAIL_SEND_DRAFT_TOOL, account):
        message = RelayedGmailMessage.model_validate(
            await _gmail_get(user_id, f"messages/{path_segment(message_id)}", GMAIL_FORMAT_FULL)
        )
    if message.payload is None:
        raise LookupError(f"Gmail returned message {message_id} without its content")
    return OriginalEmail(
        attachments=draft_email(message, []).attachments, parties=message_parties(message)
    )


async def _gmail_get(user_id: str, resource: str, format_: str) -> object:
    query: dict[str, str | list[str]] = {"format": format_}
    if format_ == GMAIL_FORMAT_METADATA:
        query["metadataHeaders"] = list(_PARTY_HEADERS)
    return await proxy_request(
        ProxyRequest(
            user_id=user_id,
            toolkit=GMAIL_TOOLKIT,
            endpoint=f"{GMAIL_API_BASE}/users/me/{resource}",
            method="GET",
            query=query,
        )
    )


def _participants(thread: GmailThreadData) -> list[str]:
    """Everyone on the thread's sent or received messages; a draft never vouches for itself."""
    return sorted(
        {
            address.lower()
            for message in thread.messages
            if GMAIL_DRAFT_LABEL not in (message.label_ids or ())
            for address in message_parties(message)
        }
    )
