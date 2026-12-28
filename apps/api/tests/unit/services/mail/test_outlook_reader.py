"""An Outlook message read as the email a send would deliver, at Composio's proxy boundary."""

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, _Call, patch

from pydantic import ValidationError
import pytest

from app.models.integrations.outlook import OutlookMessageArguments
from app.models.mail_models import DraftEmail, OriginalEmail
from app.services.composio.account_scope import current_selection
from app.services.mail.outlook_reader import read_outlook_draft, read_outlook_original
from tests.integration_account_factories import (
    make_integration_account,
    make_integration_record,
    provider_account_id,
)

pytestmark = pytest.mark.unit

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
GRAPH = "https://graph.microsoft.com/v1.0"
PRIMARY = "composio_primary"
SEND = OutlookMessageArguments(message_id="AAMk/1=")


def _scoped_or_primary(user_id: str, toolkit: str) -> str:
    selection = current_selection(toolkit)
    return selection.connected_account_id if selection else PRIMARY


@pytest.fixture
def proxy() -> Iterator[MagicMock]:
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
        yield client.tools.proxy


def _person(address: str | None, name: str = "Someone") -> dict[str, object]:
    return {"emailAddress": {"name": name, "address": address}}


def _message(**changes: object) -> dict[str, object]:
    return {
        "from": _person("dhruv@acme.com"),
        "toRecipients": [_person("vee@fund.com"), _person(None, "Board list")],
        "ccRecipients": [_person("cc@x.com")],
        "bccRecipients": [_person("bcc@x.com")],
        "replyTo": [],
        "subject": "Deck",
        "body": {"contentType": "html", "content": "<p>Hi <b>Vee</b></p>"},
        "conversationId": "c'1",
        "isDraft": True,
        "attachments": [
            {
                "id": "att-1",
                "name": "deck.pdf",
                "size": 9,
                "lastModifiedDateTime": "2026-12-28T10:00:00Z",
            }
        ],
        **changes,
    }


def _other(sender: str, *, draft: bool = False) -> dict[str, object]:
    return {
        "from": _person(sender),
        "toRecipients": [_person("Dhruv@acme.com")],
        "ccRecipients": [],
        "isDraft": draft,
    }


def _answer(message: dict[str, object], *others: dict[str, object]) -> object:
    def respond(**kwargs: object) -> SimpleNamespace:
        whole = "/messages/" in str(kwargs["endpoint"])
        return SimpleNamespace(
            status=200, data=message if whole else {"value": list(others)}, headers={}
        )

    return respond


def _query(call: _Call) -> dict[str, str]:
    return {p["name"]: p["value"] for p in call.kwargs["parameters"] if p["type"] == "query"}


async def test_the_draft_reads_as_everything_it_would_send(proxy: MagicMock) -> None:
    proxy.side_effect = _answer(
        _message(), _other("vee@fund.com"), _other("unsent@x.com", draft=True)
    )

    draft = await read_outlook_draft(USER_ID, SEND, account="ca_2@acme.com")

    assert draft == DraftEmail(
        sender="dhruv@acme.com",
        to=["vee@fund.com", "Board list"],
        cc=["cc@x.com"],
        bcc=["bcc@x.com"],
        subject="Deck",
        attachments=["deck.pdf"],
        body="Hi Vee",
        thread_participants=["dhruv@acme.com", "vee@fund.com"],
        html="<p>Hi <b>Vee</b></p>",
        attachment_sizes=[9],
        attachment_versions=["att-1 2026-12-28T10:00:00Z"],
    )
    read, conversation = proxy.call_args_list
    assert read.kwargs["endpoint"] == f"{GRAPH}/me/messages/AAMk%2F1%3D"
    assert read.kwargs["method"] == "GET"
    assert _query(read) == {
        "$select": "from,toRecipients,ccRecipients,isDraft,bccRecipients,replyTo,subject,body,"
        "conversationId",
        "$expand": "attachments($select=id,name,size,lastModifiedDateTime)",
    }
    assert conversation.kwargs["endpoint"] == f"{GRAPH}/me/messages"
    assert _query(conversation) == {
        "$filter": "conversationId eq 'c''1'",
        "$select": "from,toRecipients,ccRecipients,isDraft",
        "$top": "50",
    }
    assert read.kwargs["connected_account_id"] == provider_account_id("ca_2")
    assert conversation.kwargs["connected_account_id"] == provider_account_id("ca_2")


async def test_a_replaced_file_shows_even_when_outlook_gives_no_modified_time(
    proxy: MagicMock,
) -> None:
    drafts = []
    for attachment_id in ("att-1", "att-2"):
        file = {"id": attachment_id, "name": "deck.pdf", "size": 9, "lastModifiedDateTime": None}
        proxy.side_effect = _answer(_message(attachments=[file]))
        drafts.append(await read_outlook_draft(USER_ID, SEND, account=None))

    assert drafts[0] != drafts[1]


async def test_a_new_plain_text_draft_reads_without_a_sender_subject_or_conversation(
    proxy: MagicMock,
) -> None:
    message = _message(
        subject=None, conversationId=None, body={"contentType": "text", "content": " a <b> c "}
    )
    del message["from"]
    proxy.side_effect = _answer(message)

    draft = await read_outlook_draft(USER_ID, SEND, account=None)

    assert (draft.sender, draft.subject, draft.body, draft.html) == ("", "", "a <b> c", "")
    assert draft.thread_participants == []
    assert proxy.call_count == 1


async def test_a_shared_mailbox_is_read_where_the_send_names_it(proxy: MagicMock) -> None:
    proxy.side_effect = _answer(_message(conversationId=None))
    shared = OutlookMessageArguments(message_id="m", user_id="team@acme.com")

    await read_outlook_draft(USER_ID, shared, account=None)

    assert proxy.call_args.kwargs["endpoint"] == f"{GRAPH}/users/team%40acme.com/messages/m"


@pytest.mark.parametrize(
    ("reply_to", "answered"),
    [([], ["dhruv@acme.com"]), ([_person("desk@x.com")], ["desk@x.com"])],
)
async def test_a_reply_goes_to_the_reply_address_or_else_the_sender(
    proxy: MagicMock, reply_to: list[dict[str, object]], answered: list[str]
) -> None:
    proxy.side_effect = _answer(_message(replyTo=reply_to))

    original = await read_outlook_original(USER_ID, SEND, account="ca_2@acme.com")

    assert original == OriginalEmail(
        reply_to=answered,
        attachments=["deck.pdf"],
        parties=["dhruv@acme.com", "vee@fund.com", "Board list", "cc@x.com"],
    )
    assert proxy.call_args.kwargs["connected_account_id"] == provider_account_id("ca_2")


async def test_a_message_with_no_sender_names_nobody_to_answer(proxy: MagicMock) -> None:
    proxy.side_effect = _answer(_message(**{"from": None, "toRecipients": [], "ccRecipients": []}))

    original = await read_outlook_original(USER_ID, SEND, account=None)

    assert (original.reply_to, original.parties) == ([], [])


async def test_a_partly_listed_set_of_attachments_is_unreadable(proxy: MagicMock) -> None:
    proxy.side_effect = _answer(_message(**{"attachments@odata.nextLink": "https://next"}))

    with pytest.raises(LookupError, match=r"^Outlook listed only some attachments of AAMk/1=$"):
        await read_outlook_draft(USER_ID, SEND, account=None)


@pytest.mark.parametrize("missing", ["attachments", "bccRecipients", "toRecipients", "body"])
async def test_an_answer_missing_part_of_the_email_is_unreadable(
    proxy: MagicMock, missing: str
) -> None:
    message = _message()
    del message[missing]
    proxy.side_effect = _answer(message)

    with pytest.raises(ValidationError):
        await read_outlook_draft(USER_ID, SEND, account=None)


async def test_an_account_the_user_never_connected_is_unreadable(proxy: MagicMock) -> None:
    with pytest.raises(LookupError):
        await read_outlook_draft(USER_ID, SEND, account="stranger@x.com")

    proxy.assert_not_called()
