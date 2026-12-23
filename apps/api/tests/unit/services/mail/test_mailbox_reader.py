"""One Gmail account searched and read by code: what is asked of Gmail, as whom, and what comes back."""

from __future__ import annotations

import base64
from collections.abc import Iterator
from dataclasses import dataclass, field
from unittest.mock import patch

import pytest

from app.services.composio.account_scope import current_selection
from app.services.composio.proxy_client import ProxyRequest
from app.services.mail import mailbox_reader, thread_reader
from app.services.mail.mailbox_reader import find_messages, read_messages
from tests.integration_account_factories import (
    make_integration_account,
    make_integration_record,
    provider_account_id,
)

pytestmark = pytest.mark.unit

ME = "6812f0b3c9a14e2b7d5a91cc"
MESSAGES = "https://gmail.googleapis.com/gmail/v1/users/me/messages"


@dataclass
class Gmail:
    """Pages of ids a search finds, and every request made with the account it came as."""

    pages: list[dict[str, object] | None] = field(default_factory=list)
    asked: list[ProxyRequest] = field(default_factory=list)
    accounts: set[str | None] = field(default_factory=set)

    async def answer(self, request: ProxyRequest) -> object:
        selection = current_selection("GMAIL")
        self.accounts.add(selection.connected_account_id if selection else None)
        self.asked.append(request)
        if request.endpoint == MESSAGES:
            return self.pages.pop(0)
        id_ = request.endpoint.rsplit("/", 1)[-1]
        body = base64.urlsafe_b64encode(b"Hello\r\n\r\n\r\nthere").decode()
        return {
            "id": id_,
            "threadId": f"t-{id_}",
            "payload": {
                "mimeType": "text/plain",
                "headers": [{"name": "From", "value": f"{id_}@x.co"}],
                "body": {"data": body},
            },
        }


@pytest.fixture
def gmail() -> Iterator[Gmail]:
    box = Gmail()
    record = make_integration_record(make_integration_account("ca_2"), user_id=ME)

    async def _record(user_id: str, _integration_id: str) -> object:
        return record if user_id == ME else None

    with (
        patch.object(mailbox_reader, "proxy_request", box.answer),
        patch.object(thread_reader, "get_account_record", _record),
    ):
        yield box


def _asked(endpoint: str, **query: object) -> ProxyRequest:
    return ProxyRequest(
        user_id=ME, toolkit="GMAIL", endpoint=endpoint, method="GET", query=dict(query)
    )


def _page(first: int, count: int, token: str | None = None) -> dict[str, object]:
    return {
        "messages": [{"id": f"m{n}"} for n in range(first, first + count)],
        "nextPageToken": token,
    }


async def test_a_search_goes_page_by_page_and_asks_for_no_more_than_it_may_return(
    gmail: Gmail,
) -> None:
    gmail.pages = [_page(0, 100, "p2"), _page(100, 20, "p3")]

    found = await find_messages(ME, "ca_2", "in:inbox", limit=120)

    assert found == [f"m{n}" for n in range(120)]
    assert gmail.asked == [
        _asked(MESSAGES, q="in:inbox", maxResults=100),
        _asked(MESSAGES, q="in:inbox", maxResults=20, pageToken="p2"),  # nosec B106 — Gmail's page mark
    ]
    assert gmail.accounts == {provider_account_id("ca_2")}


async def test_a_search_ends_with_the_last_page_and_never_past_its_limit(gmail: Gmail) -> None:
    gmail.pages = [_page(0, 3)]
    assert await find_messages(ME, "ca_2", "in:inbox", limit=50) == ["m0", "m1", "m2"]
    # Gmail may send more than was asked.
    gmail.pages = [_page(0, 3)]
    assert await find_messages(ME, "ca_2", "in:inbox", limit=2) == ["m0", "m1"]
    gmail.pages = [None]
    assert await find_messages(ME, "ca_2", "in:inbox", limit=2) == []


@pytest.mark.parametrize(
    ("with_words", "asked_for", "body"),
    [(True, "full", "Hello\n\nthere"), (False, "metadata", None)],
)
async def test_messages_come_back_in_the_order_asked_with_words_only_when_wanted(
    gmail: Gmail, with_words: bool, asked_for: str, body: str | None
) -> None:
    read = await read_messages(ME, "ca_2", ["m2", "m1"], with_words=with_words)

    assert [(each.id, each.from_address, each.body) for each in read] == [
        ("m2", "m2@x.co", body),
        ("m1", "m1@x.co", body),
    ]
    assert gmail.asked == [_asked(f"{MESSAGES}/{id_}", format=asked_for) for id_ in ("m2", "m1")]
    assert gmail.accounts == {provider_account_id("ca_2")}
