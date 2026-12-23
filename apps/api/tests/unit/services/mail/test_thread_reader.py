"""One Gmail thread as code reads it: what is asked of Gmail, as which account, and what comes back."""

from __future__ import annotations

import base64
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from app.constants.email import FOUNDER_SENDER
from app.services.composio.account_scope import current_selection
from app.services.composio.proxy_client import ProxyRequest
from app.services.mail import thread_reader
from app.services.mail.thread_reader import HeadMessage, ThreadHead, read_head, read_whole
from app.utils.errors import AppError, create_error
from tests.integration_account_factories import (
    make_integration_account,
    make_integration_record,
    provider_account_id,
)

pytestmark = pytest.mark.unit

ME = "6812f0b3c9a14e2b7d5a91cc"
AT = datetime(2027, 1, 8, 9, 40, 5, 250_000, tzinfo=UTC)


@dataclass
class Gmail:
    """What Gmail holds, every request it got, and the account each came as."""

    messages: list[dict[str, object]] = field(default_factory=list)
    asked: list[ProxyRequest] = field(default_factory=list)
    accounts: list[str | None] = field(default_factory=list)
    refuses: AppError | None = None

    async def answer(self, request: ProxyRequest) -> dict[str, object]:
        selection = current_selection("GMAIL")
        self.accounts.append(selection.connected_account_id if selection else None)
        self.asked.append(request)
        if self.refuses is not None:
            raise self.refuses
        return {"id": "t", "messages": self.messages}

    def has(self, id_: str | None, *labels: str, at: datetime | None = AT, **headers: str) -> None:
        self.messages.append(
            {
                "id": id_,
                "internalDate": None if at is None else str(int(at.timestamp() * 1000)),
                "labelIds": list(labels) or None,
                "payload": {
                    "mimeType": "text/plain",
                    "headers": [
                        {"name": name.replace("_", "-"), "value": value}
                        for name, value in headers.items()
                    ],
                    "body": {"data": base64.urlsafe_b64encode(b"Hello\r\n\r\n\r\nthere").decode()},
                },
            }
        )


@pytest.fixture
def gmail() -> Iterator[Gmail]:
    box = Gmail()
    record = make_integration_record(make_integration_account("ca_2"), user_id=ME)

    async def _record(user_id: str, integration_id: str) -> object:
        return record if (user_id, integration_id) == (ME, "gmail") else None

    with (
        patch.object(thread_reader, "proxy_request", box.answer),
        patch.object(thread_reader, "get_account_record", _record),
    ):
        yield box


async def test_a_head_is_asked_for_without_words_as_the_threads_own_account(gmail: Gmail) -> None:
    await read_head(ME, "t", "ca_2")

    [asked] = gmail.asked
    assert asked == ProxyRequest(
        user_id=ME,
        toolkit="GMAIL",
        endpoint="https://gmail.googleapis.com/gmail/v1/users/me/threads/t",
        method="GET",
        query={"format": "metadata", "metadataHeaders": ["From", "X-GAIA-Mail"]},
    )
    assert gmail.accounts == [provider_account_id("ca_2")]
    assert current_selection("GMAIL") is None


async def test_with_no_account_named_the_one_in_scope_reads(gmail: Gmail) -> None:
    await read_head(ME, "t", None)

    assert gmail.accounts == [None]


async def test_an_account_no_longer_connected_is_said_and_nothing_is_read(gmail: Gmail) -> None:
    with pytest.raises(LookupError, match="Gmail account ca_9 is not connected"):
        await read_head(ME, "t", "ca_9")
    assert gmail.asked == []


async def test_a_head_says_who_wrote_when_and_which_draft_is_newest(gmail: Gmail) -> None:
    gmail.has("m1", FROM="Priya <priya@lakeside.in>")
    gmail.has("d0", "DRAFT", From="me@acme.dev")
    gmail.has("d1", "DRAFT", From="me@acme.dev")
    gmail.has("m2", "SENT", "INBOX", From="me@acme.dev")
    gmail.has("d2", "DRAFT", From="me@acme.dev")
    # The founder writes to people too: only GAIA's stamp says this one is GAIA's own.
    gmail.has("m3", "INBOX", From=FOUNDER_SENDER, X_GAIA_Mail="1")

    head = await read_head(ME, "t", "ca_2")

    assert head == ThreadHead(
        messages=(
            HeadMessage("m1", AT, is_own=False, from_gaia=False),
            HeadMessage("m2", AT, is_own=True, from_gaia=False),
            HeadMessage("m3", AT, is_own=False, from_gaia=True),
        ),
        draft_message_id="d2",
    )


async def test_a_thread_with_no_draft_names_none(gmail: Gmail) -> None:
    gmail.has("m1", "INBOX", From="priya@lakeside.in")

    head = await read_head(ME, "t", "ca_2")

    assert head is not None and head.draft_message_id is None


async def test_a_message_from_nobody_is_not_gaias(gmail: Gmail) -> None:
    gmail.has("m1", Subject="Hi")

    head = await read_head(ME, "t", "ca_2")

    assert head is not None and [m.from_gaia for m in head.messages] == [False]


@pytest.mark.parametrize(("id_", "at"), [(None, AT), ("m1", None)])
async def test_a_message_gmail_sent_by_halves_breaks_the_read(
    gmail: Gmail, id_: str | None, at: datetime | None
) -> None:
    gmail.has(id_, at=at)

    with pytest.raises(ValueError, match=r"^Gmail sent a thread message without its id or time$"):
        await read_head(ME, "t", "ca_2")


async def test_a_whole_thread_is_read_with_its_words(gmail: Gmail) -> None:
    gmail.has("m1", From="priya@lakeside.in")

    read = await read_whole(ME, "t", "ca_2")

    assert gmail.asked[0].query == {"format": "full"}
    assert gmail.asked[0].user_id == ME
    assert gmail.accounts == [provider_account_id("ca_2")]
    assert read is not None
    [message] = read
    assert (message.id, message.body) == ("m1", "Hello\n\nthere")


@pytest.mark.parametrize("read", [read_head, read_whole])
async def test_a_thread_gmail_no_longer_has_is_none_and_any_other_refusal_is_raised(
    gmail: Gmail, read: Callable[[str, str, str | None], Awaitable[object]]
) -> None:
    gmail.refuses = create_error("Not found", status_code=404)
    assert await read(ME, "t", "ca_2") is None
    gmail.refuses = create_error("Slow down", status_code=429)
    with pytest.raises(AppError, match="Slow down"):
        await read(ME, "t", "ca_2")
