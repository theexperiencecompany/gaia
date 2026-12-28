"""The bench's Gmail behaves as Gmail does, and GAIA's own tools and hooks run over it unchanged."""

from datetime import UTC, datetime, timedelta
import json
from typing import Any
from unittest.mock import MagicMock, patch
import uuid

from langchain_core.runnables.config import RunnableConfig
import pytest
from scripts.evals.core import fake_gmail
from scripts.evals.core.fake_gmail import Draft, Mailbox, mailbox_of
from scripts.evals.core.mail_search import Letter, search

from app.models.execute_models import ToolEffect
from app.services.hil.declared_effect import declared_effect

NOW = datetime.now(UTC)
LETTERS = [
    Letter(
        "m1",
        "t1",
        "Alex Chen <alex@acme-corp.com>",
        "me@x.com",
        "Invoice #4021 overdue",
        "Please pay $1,250.",
        NOW - timedelta(days=1),
        {"INBOX", "UNREAD"},
    ),
    Letter(
        "m2",
        "t2",
        "Priya <priya@northwind.io>",
        "me@x.com",
        "Board meeting",
        "A prep call on Monday?",
        NOW - timedelta(days=3),
        {"INBOX", "Label_1"},
    ),
    Letter(
        "m3",
        "t3",
        "news@digest.com",
        "me@x.com",
        "Your weekly digest",
        "Five papers.",
        NOW - timedelta(days=40),
        {"INBOX"},
    ),
    Letter(
        "m4",
        "t1",
        "me@x.com",
        "Alex Chen <alex@acme-corp.com>",
        "Re: Invoice #4021",
        "Paid today.",
        NOW,
        {"SENT"},
    ),
    Letter("m5", "t5", "x@spam.com", "me@x.com", "Win", "Invoice prize", NOW, {"SPAM"}),
]


@pytest.fixture(autouse=True)
def _answers_as_gmail() -> object:
    target = "app.services.composio.custom_tools.gmail_tools.proxy_request_sync"
    writer = "app.services.composio.hooks.gmail_hooks.current_stream_writer"
    with (
        patch(target, fake_gmail.answer_rest),
        patch(writer, return_value=MagicMock()) as stream,
    ):
        yield stream


async def _call(user_id: str, name: str, **arguments: object) -> dict[str, Any]:
    config = RunnableConfig(configurable={"user_id": user_id})
    return json.loads(await fake_gmail.GMAIL.tool(name).ainvoke(arguments, config=config))


def _user(mailbox: Mailbox | None = None) -> str:
    user_id = uuid.uuid4().hex
    if mailbox is not None:
        fake_gmail.fill_mailbox(user_id, mailbox)
    return user_id


@pytest.mark.parametrize(
    ("query", "found"),
    [
        ("", ["m4", "m1", "m2", "m3"]),
        ("invoice", ["m4", "m1"]),
        ("invoices", ["m4", "m1"]),
        ("from:acme-corp.com", ["m1"]),
        ("from:priya OR from:alex", ["m1", "m2"]),
        ("from:(priya OR alex) is:unread", ["m1"]),
        ("from:northwind.io (budget OR prep OR monday)", ["m2"]),
        ("{from:priya subject:digest}", ["m2", "m3"]),
        ("in:inbox -from:alex", ["m2", "m3"]),
        ('"prep call"', ["m2"]),
        ('"call prep"', []),
        ("label:to-do", ["m2"]),
        ("in:sent", ["m4"]),
        ("newer_than:7d in:inbox", ["m1", "m2"]),
        (f"before:{NOW - timedelta(days=30):%Y/%m/%d}", ["m3"]),
        (f"after:{int((NOW - timedelta(days=2)).timestamp())}", ["m4", "m1"]),
        ("has:attachment", []),
        ("voice", []),
        ("in:anywhere prize", ["m5"]),
    ],
)
def test_a_search_finds_what_gmail_would(query: str, found: list[str]) -> None:
    assert [letter.id for letter in search(LETTERS, query, {"Label_1": "To do"})] == found


async def test_gaias_own_search_and_thread_tools_run_over_it() -> None:
    user_id = _user(Mailbox(LETTERS))

    found = await _call(user_id, "GMAIL_FETCH_MESSAGES", query="from:alex", fields=["body"])
    thread = await _call(user_id, "GMAIL_FETCH_THREAD", thread_ids=["t1", "gone"])

    [message] = found["data"]["messages"]
    assert message["body"] == "Please pay $1,250."
    assert "m4" in json.dumps(thread)
    assert "gone" in json.dumps(thread["data"]["missing_thread_ids"])


async def test_invalid_arguments_come_back_as_a_failed_call() -> None:
    result = await _call(_user(), "GMAIL_FETCH_THREAD", thread_id="t1")

    assert result["successful"] is False
    assert "thread_ids" in result["error"]


async def test_a_draft_reply_gets_gaias_card_and_stays_in_its_thread(
    _answers_as_gmail: MagicMock,
) -> None:
    user_id = _user()

    result = await _call(
        user_id,
        "GMAIL_CREATE_EMAIL_DRAFT",
        recipient_email="priya@northwind.io",
        subject="Re: prep",
        body="No.",
        thread_id="t11",
    )

    [draft] = mailbox_of(user_id).drafts
    assert (result["successful"], result["data"]["id"]) == (True, draft.id)
    assert result["data"]["message"]["threadId"] == "t11"
    [card] = _answers_as_gmail.return_value.call_args.args[0]["email_compose_data"]
    assert (card["subject"], card["open_url"]) == ("Re: prep", result["data"]["display_url"])
    assert draft.id in json.dumps(await _call(user_id, "GMAIL_FETCH_THREAD", thread_ids=["t11"]))


async def test_an_updated_draft_keeps_its_thread_and_every_recipient() -> None:
    box = Mailbox([])
    box.drafts.append(Draft(id="r-1", to=["a@x.com"], subject="Hi", thread_id="t1"))

    await _call(
        _user(box),
        "GMAIL_UPDATE_DRAFT",
        draft_id="r-1",
        recipient_email="a@x.com",
        extra_recipients=["b@y.com"],
        cc=["c@z.com"],
        subject="Hello",
    )

    [draft] = box.drafts
    assert (draft.to, draft.cc, draft.subject) == (["a@x.com", "b@y.com"], ["c@z.com"], "Hello")
    assert draft.thread_id == "t1"


async def test_a_draft_that_does_not_exist_cannot_be_updated_or_sent() -> None:
    box = Mailbox([])
    user_id = _user(box)

    for name in ("GMAIL_UPDATE_DRAFT", "GMAIL_SEND_DRAFT", "GMAIL_DELETE_DRAFT"):
        result = await _call(user_id, name, draft_id="missing")
        assert (result["successful"], result["error"]) == (False, "draft not found: missing")
    assert (box.drafts, box.sent) == ([], [])


async def test_a_label_goes_on_by_its_id_and_never_by_its_name() -> None:
    user_id = _user()
    made = await _call(user_id, "GMAIL_CREATE_LABEL", label_name="Finance")

    by_name = await _call(
        user_id, "GMAIL_ADD_LABEL_TO_EMAIL", message_id="m2", add_label_ids=["Finance"]
    )
    assert (by_name["successful"], by_name["error"]) == (False, "Invalid label: Finance")

    label_id = made["data"]["id"]
    await _call(user_id, "GMAIL_ADD_LABEL_TO_EMAIL", message_id="m2", add_label_ids=[label_id])
    assert mailbox_of(user_id).labelled() == {"finance": ["m2"]}

    await _call(user_id, "GMAIL_ADD_LABEL_TO_EMAIL", message_id="m2", remove_label_ids=[label_id])
    assert mailbox_of(user_id).labelled() == {}


def test_the_committed_mail_is_from_this_week() -> None:
    newest = max(letter.at for letter in fake_gmail.corpus())

    assert timedelta(0) <= datetime.now(UTC) - newest < timedelta(days=1)
    assert not any("{+" in letter.body for letter in fake_gmail.corpus())


def test_a_partial_update_leaves_the_rest_of_the_draft_as_it_was() -> None:
    """Regression: a new body alone emptied the recipients and the subject."""
    box = Mailbox([])
    box.drafts.append(Draft("r-1", ["ana@a.example"], "Quote", "old", cc=["bo@b.example"]))

    fake_gmail._update_draft(box, {"draft_id": "r-1", "body": "new", "subject": None, "cc": []})

    draft = box.drafts[0]
    assert (draft.to, draft.subject, draft.body, draft.cc) == (
        ["ana@a.example"],
        "Quote",
        "new",
        [],
    )


@pytest.mark.parametrize("kept_in", ["drafts", "sent"])
def test_a_label_stays_on_a_message_the_user_wrote(kept_in: str) -> None:
    """Regression: the label went onto a copy, and the next read had none."""
    box = Mailbox([])
    getattr(box, kept_in).append(Draft("r-1", ["ana@a.example"]))
    label = str(fake_gmail._create_label(box, {"label_name": "Quotes"})["id"])

    box.relabel(["m_r-1"], [label], [])

    assert box.labelled() == {"quotes": ["m_r-1"]}


def test_a_sent_draft_is_no_longer_a_draft() -> None:
    box = Mailbox([])
    box.drafts.append(Draft("r-1", ["ana@a.example"]))

    fake_gmail._send_draft(box, {"draft_id": "r-1"})

    assert box.letter("m_r-1").labels == {"SENT"}


def test_a_new_label_never_takes_the_id_of_one_still_there() -> None:
    """Regression: with A deleted, creating C gave it B's id, and B's mail turned up under C."""
    box = Mailbox([])
    first, second = (
        str(fake_gmail._create_label(box, {"label_name": name})["id"]) for name in ("A", "B")
    )
    fake_gmail._delete_label(box, {"label_id": first})

    fake_gmail._create_label(box, {"label_name": "C"})

    assert box.label_names[second] == "B"
    assert sorted(box.label_names.values()) == ["B", "C"]


@pytest.mark.parametrize(
    ("name", "effect"), [("GMAIL_FETCH_MESSAGES", ToolEffect.READ), ("GMAIL_SEND_EMAIL", None)]
)
def test_a_reading_tool_says_so_as_in_production(name: str, effect: ToolEffect | None) -> None:
    assert declared_effect(fake_gmail.GMAIL.tool(name)) is effect
