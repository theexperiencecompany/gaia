"""A Gmail draft read as the email it would send, at Composio's proxy boundary."""

import base64
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.mail_models import DraftEmail, OriginalEmail
from app.services.composio.account_scope import current_selection
from app.services.mail.draft_reader import read_gmail_draft, read_gmail_original
from tests.integration_account_factories import (
    make_integration_account,
    make_integration_record,
    provider_account_id,
)

pytestmark = pytest.mark.unit

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
PRIMARY = "composio_primary"


@pytest.fixture
def composio() -> Iterator[SimpleNamespace]:
    client = MagicMock()
    record = make_integration_record(
        make_integration_account("ca_1"), make_integration_account("ca_2"), user_id=USER_ID
    )
    with (
        patch("app.services.composio.proxy_client._get_composio", return_value=client),
        patch(
            "app.agents.tools.execute.account_choice.get_account_record",
            AsyncMock(return_value=record),
        ),
        patch(
            "app.services.composio.proxy_client.scoped_connected_account_id",
            wraps=_scoped_or_primary,
        ),
    ):
        yield SimpleNamespace(proxy=client.tools.proxy)


def _scoped_or_primary(user_id: str, toolkit: str) -> str:
    selection = current_selection(toolkit)
    return selection.connected_account_id if selection else PRIMARY


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode()


def _draft(headers: dict[str, str], *, attachment: str | None = None) -> SimpleNamespace:
    parts = [{"mimeType": "text/plain", "body": {"data": _b64("Hi Vee,\n\nThe deck is attached.")}}]
    if attachment:
        parts.append(
            {"mimeType": "application/pdf", "filename": attachment, "body": {"attachmentId": "a1"}}
        )
    payload = {
        "mimeType": "multipart/mixed",
        "headers": [{"name": name, "value": value} for name, value in headers.items()],
        "parts": parts,
    }
    data = {"id": "r-77", "message": {"id": "m1", "threadId": "t1", "payload": payload}}
    return SimpleNamespace(status=200, data=data, headers={})


def _thread(*messages: tuple[list[str], dict[str, str]]) -> SimpleNamespace:
    data = {
        "id": "t1",
        "messages": [
            {
                "id": f"m{i}",
                "labelIds": labels,
                "payload": {"headers": [{"name": k, "value": v} for k, v in headers.items()]},
            }
            for i, (labels, headers) in enumerate(messages, start=1)
        ],
    }
    return SimpleNamespace(status=200, data=data, headers={})


def _answer(draft: SimpleNamespace, thread: SimpleNamespace | None = None) -> object:
    """Answer the draft read, then the thread read, by the endpoint each asks for."""

    def respond(**kwargs: object) -> SimpleNamespace:
        endpoint = str(kwargs["endpoint"])
        if "/threads/" in endpoint:
            return thread or _thread()
        return draft

    return respond


async def test_the_draft_reads_as_its_recipients_subject_attachments_and_body(
    composio: SimpleNamespace,
) -> None:
    composio.proxy.side_effect = _answer(
        _draft(
            {
                "From": "Dhruv <ca_1@acme.com>",
                "To": "Vee Fakhr <vee@fund.com>, ops@fund.com",
                "Cc": "aryan@heygaia.io",
                "Bcc": "Board <board@heygaia.io>",
                "Subject": "Re: GAIA pitch deck",
            },
            attachment="GAIA deck.pdf",
        )
    )

    draft = await read_gmail_draft(USER_ID, "r-77", account=None)

    assert draft == DraftEmail(
        sender="Dhruv <ca_1@acme.com>",
        to=["vee@fund.com", "ops@fund.com"],
        cc=["aryan@heygaia.io"],
        bcc=["board@heygaia.io"],
        subject="Re: GAIA pitch deck",
        attachments=["GAIA deck.pdf"],
        body="Hi Vee,\n\nThe deck is attached.",
        attachment_sizes=[None],
        attachment_versions=["m1"],
    )


async def test_a_forwarded_message_reads_as_its_attachments_and_the_people_on_it(
    composio: SimpleNamespace,
) -> None:
    held = _draft({"From": "Sam <sam@x.com>", "To": "vee@fund.com"}, attachment="contract.pdf")
    composio.proxy.return_value = SimpleNamespace(status=200, data=held.data["message"], headers={})

    original = await read_gmail_original(USER_ID, "m/1", account="ca_2@acme.com")

    assert original == OriginalEmail(
        attachments=["contract.pdf"], parties=["sam@x.com", "vee@fund.com"]
    )
    call = composio.proxy.call_args.kwargs
    assert call["endpoint"].endswith("/users/me/messages/m%2F1")
    assert {"name": "format", "type": "query", "value": "full"} in call["parameters"]
    assert call["connected_account_id"] == provider_account_id("ca_2")


async def test_a_message_without_its_content_is_unreadable(composio: SimpleNamespace) -> None:
    composio.proxy.return_value = SimpleNamespace(status=200, data={"id": "m1"}, headers={})

    with pytest.raises(LookupError, match=r"^Gmail returned message m1 without its content$"):
        await read_gmail_original(USER_ID, "m1", account=None)


async def test_it_reads_the_draft_from_the_account_the_send_acts_as(
    composio: SimpleNamespace,
) -> None:
    composio.proxy.side_effect = _answer(_draft({"To": "vee@fund.com"}))

    await read_gmail_draft(USER_ID, "r-77", account="ca_2@acme.com")

    call = composio.proxy.call_args_list[0].kwargs
    assert call["connected_account_id"] == provider_account_id("ca_2")
    assert call["endpoint"].endswith("/users/me/drafts/r-77")
    assert call["method"] == "GET"


async def test_without_a_named_account_it_reads_the_users_primary(
    composio: SimpleNamespace,
) -> None:
    composio.proxy.side_effect = _answer(_draft({"To": "vee@fund.com"}))

    await read_gmail_draft(USER_ID, "r-77", account=None)

    assert all(
        call.kwargs["connected_account_id"] == provider_account_id("ca_1")
        for call in composio.proxy.call_args_list
    )


async def test_a_draft_id_cannot_reach_another_endpoint(composio: SimpleNamespace) -> None:
    composio.proxy.side_effect = _answer(_draft({"To": "vee@fund.com"}))

    await read_gmail_draft(USER_ID, "../messages/m9", account=None)

    assert (
        composio.proxy.call_args_list[0]
        .kwargs["endpoint"]
        .endswith("/users/me/drafts/..%2Fmessages%2Fm9")
    )


async def test_an_account_the_user_never_connected_raises(composio: SimpleNamespace) -> None:
    with pytest.raises(LookupError, match="nobody@else.com"):
        await read_gmail_draft(USER_ID, "r-77", account="nobody@else.com")

    composio.proxy.assert_not_called()


async def test_a_draft_gmail_returns_without_its_message_raises(
    composio: SimpleNamespace,
) -> None:
    composio.proxy.return_value = SimpleNamespace(status=200, data={"id": "r-77"}, headers={})

    with pytest.raises(LookupError, match="r-77"):
        await read_gmail_draft(USER_ID, "r-77", account=None)


async def test_the_people_already_on_the_drafts_thread_are_its_participants(
    composio: SimpleNamespace,
) -> None:
    composio.proxy.side_effect = _answer(
        _draft({"To": "vee@fund.com"}),
        _thread(
            (["INBOX"], {"From": "Vee Fakhr <vee@fund.com>", "To": "ca_1@acme.com"}),
            (["SENT"], {"From": "ca_1@acme.com", "To": "vee@fund.com", "Cc": "ops@fund.com"}),
            # The draft itself: who it names is what is being checked, never its own proof.
            (["DRAFT"], {"From": "ca_1@acme.com", "To": "mallory@evil.com"}),
        ),
    )

    draft = await read_gmail_draft(USER_ID, "r-77", account=None)

    assert sorted(draft.thread_participants) == ["ca_1@acme.com", "ops@fund.com", "vee@fund.com"]
    thread_read = composio.proxy.call_args_list[1].kwargs
    assert thread_read["endpoint"].endswith("/users/me/threads/t1")
    assert thread_read["connected_account_id"] == provider_account_id("ca_1")


async def test_a_new_draft_alone_on_its_thread_has_no_participants(
    composio: SimpleNamespace,
) -> None:
    composio.proxy.side_effect = _answer(
        _draft({"To": "vee@fund.com"}),
        _thread((["DRAFT"], {"From": "ca_1@acme.com", "To": "vee@fund.com"})),
    )

    draft = await read_gmail_draft(USER_ID, "r-77", account=None)

    assert draft.thread_participants == []


def _query(parameters: list[dict[str, str]]) -> list[tuple[str, str]]:
    """Return the query string Gmail receives, as (name, value) pairs in order."""
    return [(p["name"], p["value"]) for p in parameters if p["type"] == "query"]


async def test_the_draft_is_read_whole_and_its_thread_only_for_who_is_on_it(
    composio: SimpleNamespace,
) -> None:
    composio.proxy.side_effect = _answer(_draft({"To": "vee@fund.com"}))

    await read_gmail_draft(USER_ID, "r-77", account=None)

    draft_read, thread_read = composio.proxy.call_args_list
    assert _query(draft_read.kwargs["parameters"]) == [("format", "full")]
    assert _query(thread_read.kwargs["parameters"]) == [
        ("format", "metadata"),
        ("metadataHeaders", "From"),
        ("metadataHeaders", "To"),
        ("metadataHeaders", "Cc"),
    ]


async def test_a_thread_id_cannot_reach_another_endpoint(composio: SimpleNamespace) -> None:
    draft = _draft({"To": "vee@fund.com"})
    draft.data["message"]["threadId"] = "../drafts/r-9"
    composio.proxy.side_effect = _answer(draft)

    await read_gmail_draft(USER_ID, "r-77", account=None)

    assert (
        composio.proxy.call_args_list[1]
        .kwargs["endpoint"]
        .endswith("/users/me/threads/..%2Fdrafts%2Fr-9")
    )


async def test_a_draft_on_no_thread_reads_no_thread(composio: SimpleNamespace) -> None:
    draft = _draft({"To": "vee@fund.com"})
    del draft.data["message"]["threadId"]
    composio.proxy.side_effect = _answer(draft)

    result = await read_gmail_draft(USER_ID, "r-77", account=None)

    assert result.thread_participants == []
    assert composio.proxy.call_count == 1
