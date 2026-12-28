"""Read an Outlook message as the email a send would deliver, from the mailbox that would send it."""

from app.constants.hil import OUTLOOK_SEND_DRAFT_TOOL
from app.constants.integrations import GRAPH_API_BASE
from app.models.integrations.outlook import (
    OUTLOOK_OWN_MAILBOX,
    GraphConversation,
    GraphMessage,
    GraphMessageParties,
    GraphRecipient,
    OutlookMessageArguments,
)
from app.models.mail_models import DraftEmail, OriginalEmail
from app.services.composio.proxy_client import ProxyRequest, proxy_request
from app.services.mail.mailbox import path_segment, sending_mailbox
from app.utils.email_body_normalizer import html_to_text

OUTLOOK_TOOLKIT = "OUTLOOK"
_PARTY_FIELDS = "from,toRecipients,ccRecipients,isDraft"
_MESSAGE_QUERY = {
    "$select": f"{_PARTY_FIELDS},bccRecipients,replyTo,subject,body,conversationId",
    "$expand": "attachments($select=id,name,size,lastModifiedDateTime)",
}
_CONVERSATION_MESSAGES = 50


async def read_outlook_draft(
    user_id: str, send: OutlookMessageArguments, *, account: str | None
) -> DraftEmail:
    """Return the draft as Outlook holds it now, with the people already on its conversation.

    Raises LookupError or the proxy's own error when any part of it cannot be read.
    """
    with await sending_mailbox(user_id, OUTLOOK_SEND_DRAFT_TOOL, account):
        message = await _message(user_id, send)
        conversation = await _conversation(user_id, send, message.conversation_id)
    is_html = message.body.content_type.lower() == "html"
    content = message.body.content
    return DraftEmail(
        sender=next(iter(_addresses([message.sender] if message.sender else [])), ""),
        to=_addresses(message.to),
        cc=_addresses(message.cc),
        bcc=_addresses(message.bcc),
        subject=message.subject or "",
        attachments=[attachment.name for attachment in message.attachments],
        body=(html_to_text(content) if is_html else content).strip(),
        thread_participants=sorted(
            {
                address.lower()
                for other in conversation
                if not other.is_draft
                for address in _parties(other)
            }
        ),
        html=content if is_html else "",
        attachment_sizes=[attachment.size for attachment in message.attachments],
        # Outlook may leave the modified time out, so the attachment's own id counts too.
        attachment_versions=[
            f"{attachment.id} {attachment.last_modified}" for attachment in message.attachments
        ],
    )


async def read_outlook_original(
    user_id: str, send: OutlookMessageArguments, *, account: str | None
) -> OriginalEmail:
    """Return what the message a reply or forward acts on adds to it.

    Raises LookupError or the proxy's own error when any part of it cannot be read.
    """
    with await sending_mailbox(user_id, OUTLOOK_SEND_DRAFT_TOOL, account):
        message = await _message(user_id, send)
    answered = message.reply_to or ([message.sender] if message.sender else [])
    return OriginalEmail(
        reply_to=_addresses(answered),
        attachments=[attachment.name for attachment in message.attachments],
        parties=_parties(message),
    )


async def _message(user_id: str, send: OutlookMessageArguments) -> GraphMessage:
    message = GraphMessage.model_validate(
        await _graph_get(user_id, send, f"messages/{path_segment(send.message_id)}", _MESSAGE_QUERY)
    )
    if message.more_attachments:
        raise LookupError(f"Outlook listed only some attachments of {send.message_id}")
    return message


async def _conversation(
    user_id: str, send: OutlookMessageArguments, conversation_id: str | None
) -> list[GraphMessageParties]:
    if not conversation_id:
        return []
    quoted = conversation_id.replace("'", "''")
    query: dict[str, str | int] = {
        "$filter": f"conversationId eq '{quoted}'",
        "$select": _PARTY_FIELDS,
        "$top": _CONVERSATION_MESSAGES,
    }
    page = await _graph_get(user_id, send, "messages", query)
    return GraphConversation.model_validate(page).value


async def _graph_get(
    user_id: str,
    send: OutlookMessageArguments,
    resource: str,
    query: dict[str, str] | dict[str, str | int],
) -> object:
    own = send.user_id == OUTLOOK_OWN_MAILBOX
    mailbox = OUTLOOK_OWN_MAILBOX if own else f"users/{path_segment(send.user_id)}"
    return await proxy_request(
        ProxyRequest(
            user_id=user_id,
            toolkit=OUTLOOK_TOOLKIT,
            endpoint=f"{GRAPH_API_BASE}/{mailbox}/{resource}",
            method="GET",
            query=dict(query),
        )
    )


def _parties(message: GraphMessageParties) -> list[str]:
    sender = [message.sender] if message.sender else []
    return _addresses([*sender, *message.to, *message.cc])


def _addresses(recipients: list[GraphRecipient]) -> list[str]:
    """Return each recipient's address, or the name of one Outlook has not resolved."""
    mailboxes = [recipient.email_address for recipient in recipients]
    return [shown for mailbox in mailboxes if (shown := mailbox.address or mailbox.name)]
