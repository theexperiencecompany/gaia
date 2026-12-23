"""One Gmail thread read by code: its head (who wrote when, and any draft), or every message whole."""

from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from http import HTTPStatus
from urllib.parse import quote

from app.agents.templates.mail_templates import build_message_view
from app.constants.email import GAIA_MAIL_HEADER
from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.models.agent_config import ComposioAccountSelection
from app.models.composio_schemas.gmail import GmailMessageView
from app.models.integrations.gmail import GmailThreadData
from app.models.integrations.gmail_messages import RelayedGmailMessage
from app.services.composio.account_scope import account_scope
from app.services.composio.custom_tools.gmail_constants import (
    GMAIL_API_BASE,
    GMAIL_DRAFT_LABEL,
    GMAIL_FORMAT_FULL,
    GMAIL_FORMAT_METADATA,
    GMAIL_SENT_LABEL,
    GMAIL_TOOLKIT,
)
from app.services.composio.proxy_client import ProxyRequest, proxy_request
from app.services.integrations.integration_accounts import get_account_record
from app.services.mail.own_mail import sent_by_gaia
from app.utils.errors import AppError

_FROM = "From"


@dataclass(frozen=True, slots=True)
class HeadMessage:
    """One message of a thread, without its words."""

    id: str
    at: datetime
    #: The user sent it.
    is_own: bool
    from_gaia: bool


@dataclass(frozen=True, slots=True)
class ThreadHead:
    """A thread's messages oldest first, and the message id of the draft on it, if any."""

    messages: tuple[HeadMessage, ...]
    draft_message_id: str | None = None

    @property
    def newest(self) -> HeadMessage | None:
        return self.messages[-1] if self.messages else None

    @property
    def is_only_gaias(self) -> bool:
        """Whether nobody but GAIA ever wrote to the user on it."""
        theirs = [message for message in self.messages if not message.is_own]
        return bool(theirs) and all(message.from_gaia for message in theirs)


async def gmail_account_scope(user_id: str, account_id: str | None) -> AbstractContextManager[None]:
    """Scope reads to the account a GAIA account id names; None keeps the account already in scope."""
    if account_id is None:
        return nullcontext()
    record = await get_account_record(user_id, GMAIL_INTEGRATION_ID)
    account = record.find_account(account_id) if record else None
    if account is None:
        raise LookupError(f"Gmail account {account_id} is not connected for this user")
    return account_scope(
        ComposioAccountSelection(
            toolkit=GMAIL_TOOLKIT, connected_account_id=account.connected_account_id
        )
    )


async def read_head(user_id: str, thread_id: str, account_id: str | None) -> ThreadHead | None:
    """Read who wrote on a thread and when, in one small call; None when Gmail no longer has it."""
    thread = await _read(
        user_id,
        thread_id,
        account_id,
        {"format": GMAIL_FORMAT_METADATA, "metadataHeaders": [_FROM, GAIA_MAIL_HEADER]},
    )
    if thread is None:
        return None
    drafts = [m.id for m in thread.messages if m.id and GMAIL_DRAFT_LABEL in (m.label_ids or ())]
    return ThreadHead(
        messages=tuple(
            _head_message(m)
            for m in thread.messages
            if GMAIL_DRAFT_LABEL not in (m.label_ids or ())
        ),
        draft_message_id=drafts[-1] if drafts else None,
    )


async def read_whole(
    user_id: str, thread_id: str, account_id: str | None
) -> list[GmailMessageView] | None:
    """Read every message of a thread with its words, drafts included; None when Gmail no longer has it."""
    thread = await _read(user_id, thread_id, account_id, {"format": GMAIL_FORMAT_FULL})
    if thread is None:
        return None
    return [build_message_view(message, body_processing="normalize") for message in thread.messages]


async def _read(
    user_id: str, thread_id: str, account_id: str | None, query: dict[str, str | list[str]]
) -> GmailThreadData | None:
    with await gmail_account_scope(user_id, account_id):
        try:
            data = await proxy_request(
                ProxyRequest(
                    user_id=user_id,
                    toolkit=GMAIL_TOOLKIT,
                    endpoint=f"{GMAIL_API_BASE}/users/me/threads/{quote(thread_id, safe='')}",
                    method="GET",
                    query=query,
                )
            )
        except AppError as error:
            if error.status_code == HTTPStatus.NOT_FOUND:
                return None
            raise
    return GmailThreadData.model_validate(data)


def _head_message(message: RelayedGmailMessage) -> HeadMessage:
    if message.id is None or message.internal_date is None:
        raise ValueError("Gmail sent a thread message without its id or time")
    headers = (message.payload.headers if message.payload else None) or []
    sender = next((h.value for h in headers if h.name.casefold() == _FROM.casefold()), None)
    return HeadMessage(
        id=message.id,
        at=datetime.fromtimestamp(int(message.internal_date) / 1000, UTC),
        is_own=GMAIL_SENT_LABEL in (message.label_ids or ()),
        from_gaia=sent_by_gaia(sender or "", headers),
    )
