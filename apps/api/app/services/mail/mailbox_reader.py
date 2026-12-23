"""One Gmail account read by code: which messages match a search, and each of them as the agent's tools show it."""

import asyncio
from collections.abc import Sequence

from app.agents.templates.mail_templates import build_message_view
from app.models.composio_schemas.gmail import GmailMessagesListResponse, GmailMessageView
from app.models.integrations.gmail_messages import RelayedGmailMessage
from app.services.composio.custom_tools.gmail_constants import (
    GMAIL_API_BASE,
    GMAIL_FORMAT_FULL,
    GMAIL_FORMAT_METADATA,
    GMAIL_TOOLKIT,
)
from app.services.composio.proxy_client import ProxyRequest, proxy_request
from app.services.mail.thread_reader import gmail_account_scope

#: Messages read from one account at the same time.
_AT_ONCE = 10
_PAGE = 100


async def find_messages(
    user_id: str, account_id: str | None, query: str, *, limit: int
) -> list[str]:
    """Return the ids of the messages a Gmail search finds, newest first, at most limit of them."""
    found: list[str] = []
    page: str | None = None
    with await gmail_account_scope(user_id, account_id):
        while len(found) < limit:
            asked: dict[str, str | int] = {"q": query, "maxResults": min(_PAGE, limit - len(found))}
            if page is not None:
                asked["pageToken"] = page
            read = GmailMessagesListResponse.model_validate(
                await proxy_request(
                    ProxyRequest(
                        user_id=user_id,
                        toolkit=GMAIL_TOOLKIT,
                        endpoint=f"{GMAIL_API_BASE}/users/me/messages",
                        method="GET",
                        query=asked,
                    )
                )
                or {}
            )
            found += [message.id for message in read.messages if message.id]
            page = read.next_page_token
            if page is None:
                break
    return found[:limit]


async def read_messages(
    user_id: str, account_id: str | None, message_ids: Sequence[str], *, with_words: bool
) -> list[GmailMessageView]:
    """Read messages in the order given; without their words, only who wrote and about what."""
    at_once = asyncio.Semaphore(_AT_ONCE)

    async def _read(message_id: str) -> GmailMessageView:
        async with at_once:
            data = await proxy_request(
                ProxyRequest(
                    user_id=user_id,
                    toolkit=GMAIL_TOOLKIT,
                    endpoint=f"{GMAIL_API_BASE}/users/me/messages/{message_id}",
                    method="GET",
                    query={"format": GMAIL_FORMAT_FULL if with_words else GMAIL_FORMAT_METADATA},
                )
            )
        return build_message_view(
            RelayedGmailMessage.model_validate(data),
            body_processing="normalize" if with_words else "none",
        )

    with await gmail_account_scope(user_id, account_id):
        return list(await asyncio.gather(*(_read(each) for each in message_ids)))
