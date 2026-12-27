"""Read a Gmail draft as the email it would send, or a message it has, from the account that sends it, and the files on it."""

import base64
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, nullcontext
from urllib.parse import quote

from app.agents.templates.mail_templates import draft_email, held_files, message_parties
from app.agents.tools.execute.account_choice import choose_account
from app.constants.hil import GMAIL_SEND_DRAFT_TOOL
from app.models.composio_schemas.gmail import GmailPartBody
from app.models.execute_models import DispatchError
from app.models.integrations.gmail import GmailDraftDetailData, GmailThreadData
from app.models.integrations.gmail_messages import RelayedGmailMessage
from app.models.mail_models import DraftEmail
from app.services.composio.account_scope import account_scope
from app.services.composio.custom_tools.gmail_constants import (
    GMAIL_API_BASE,
    GMAIL_DRAFT_LABEL,
    GMAIL_FORMAT_FULL,
    GMAIL_FORMAT_METADATA,
    GMAIL_TOOLKIT,
)
from app.services.composio.proxy_client import ProxyRequest, proxy_request

# Only who each message is between: the thread read costs headers, never bodies.
_PARTY_HEADERS = ("From", "To", "Cc")


async def read_gmail_draft(user_id: str, draft_id: str, *, account: str | None) -> DraftEmail:
    """Return the draft as Gmail holds it now, with the people already on its thread.

    account names the sending account, None its primary. Raises LookupError for an
    account the user never connected or a draft with no message, and the proxy's own
    error when Gmail cannot read either.
    """
    async with sending_account(user_id, account):
        message = await draft_message(user_id, draft_id)
        thread_id = message.thread_id
        thread = (
            GmailThreadData.model_validate(
                await _gmail_get(user_id, f"threads/{segment(thread_id)}", GMAIL_FORMAT_METADATA)
            )
            if thread_id
            else GmailThreadData()
        )
    read = draft_email(message, _participants(thread))
    return read.model_copy(update={"thread_id": thread_id})


async def read_draft_file(
    user_id: str, draft_id: str, file_id: str, *, account: str | None
) -> bytes:
    """Return the bytes of a file on a draft; raise LookupError when the draft has no such file any more."""
    async with sending_account(user_id, account):
        return await _bytes_on(user_id, await draft_message(user_id, draft_id), file_id)


async def read_gmail_message(user_id: str, message_id: str, *, account: str | None) -> DraftEmail:
    """Return a message as Gmail has it; the people on its thread are not looked up."""
    async with sending_account(user_id, account):
        return draft_email(await _message(user_id, message_id), [])


async def read_gmail_message_file(
    user_id: str, message_id: str, file_id: str, *, account: str | None
) -> bytes:
    """Return the bytes of a file on a message; raise LookupError when it has no such file."""
    async with sending_account(user_id, account):
        return await _bytes_on(user_id, await _message(user_id, message_id), file_id)


async def _message(user_id: str, message_id: str) -> RelayedGmailMessage:
    held = await _gmail_get(user_id, f"messages/{segment(message_id)}", GMAIL_FORMAT_FULL)
    return RelayedGmailMessage.model_validate(held)


async def _bytes_on(user_id: str, message: RelayedGmailMessage, file_id: str) -> bytes:
    part = next((each.part for each in held_files(message) if each.file.id == file_id), None)
    body = part.body if part is not None else None
    if body is None:
        raise LookupError(f"message {message.id} has no file {file_id}")
    if body.data is None and body.attachment_id is not None:
        held = f"messages/{segment(message.id or '')}/attachments/{segment(body.attachment_id)}"
        body = GmailPartBody.model_validate(await _gmail_get(user_id, held))
    # Gmail leaves out the padding now and then; more of it than needed does no harm.
    return base64.urlsafe_b64decode(f"{body.data or ''}==")


@asynccontextmanager
async def sending_account(
    user_id: str, account: str | None, tool_name: str = GMAIL_SEND_DRAFT_TOOL
) -> AsyncGenerator[None]:
    """Have what the mail app is asked meanwhile be asked of the account a mail is sent from."""
    choice = await choose_account(user_id, tool_name, account)
    if isinstance(choice, DispatchError):
        raise LookupError(choice.detail)
    with account_scope(choice.selection) if choice else nullcontext():
        yield


async def draft_message(
    user_id: str, draft_id: str, format_: str = GMAIL_FORMAT_FULL
) -> RelayedGmailMessage:
    """Return the message a draft holds; raise LookupError when it holds none."""
    draft = GmailDraftDetailData.model_validate(
        await _gmail_get(user_id, f"drafts/{segment(draft_id)}", format_)
    )
    if draft.message is None:
        raise LookupError(f"Gmail returned draft {draft_id} without its message")
    return draft.message


def segment(resource_id: str) -> str:
    """Escape an id into one path segment, so no id can reach another endpoint."""
    return quote(resource_id, safe="")  # pragma: no mutate -- added letters are always safe


async def _gmail_get(user_id: str, resource: str, format_: str | None = None) -> object:
    query: dict[str, str | list[str]] = {"format": format_} if format_ is not None else {}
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
