"""The capability eval's fake Gmail hands a draft call what production hands it: Gmail's ids, behind GAIA's hooks."""

import json
from unittest.mock import MagicMock, patch

from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import StructuredTool
from scripts.evals.suites import capability

USER_ID = "u-fake-gmail"


async def test_a_fake_draft_runs_gaias_hooks_around_gmails_own_result() -> None:
    tool = capability._make_gmail_tool("GMAIL_CREATE_EMAIL_DRAFT")
    assert isinstance(tool, StructuredTool)
    config = RunnableConfig(configurable={"user_id": USER_ID})
    writer = MagicMock()
    with patch(
        "app.services.composio.hooks.gmail_hooks.current_stream_writer", return_value=writer
    ):
        result = json.loads(
            await tool.ainvoke(
                {
                    "to": ["priya@northwind.io"],
                    "subject": "Monday prep",
                    "body": "Hi Priya, I can't make Monday.",
                },
                config=config,
            )
        )

    assert result["successful"] is True
    [draft] = capability._mailbox_state(USER_ID).drafts
    assert set(result["data"]) == {"id", "display_url", "message"}
    assert draft["id"] == result["data"]["id"]
    [card] = writer.call_args.args[0]["email_compose_data"]
    assert (card["subject"], card["open_url"]) == ("Monday prep", result["data"]["display_url"])


async def test_a_fake_draft_reply_stays_in_the_thread_it_answers() -> None:
    """A fake that gave every draft a new thread made the agent ask whether to delete a stray draft."""
    tool = capability._make_gmail_tool("GMAIL_CREATE_EMAIL_DRAFT")
    assert isinstance(tool, StructuredTool)
    with patch(
        "app.services.composio.hooks.gmail_hooks.current_stream_writer",
        return_value=MagicMock(),
    ):
        result = json.loads(
            await tool.ainvoke(
                {
                    "to": ["priya@northwind.io"],
                    "subject": "Re: prep",
                    "body": "No.",
                    "thread_id": "t1",
                },
                config=RunnableConfig(configurable={"user_id": "u-thread"}),
            )
        )

    assert result["data"]["message"]["threadId"] == "t1"


def test_updating_a_draft_that_does_not_exist_fails_and_leaves_the_mailbox_alone() -> None:
    state = capability._mailbox_state("u-update-missing")

    result = json.loads(
        capability._op_update_draft(state, {"draft_id": "missing", "subject": "Hi", "body": "b"})
    )

    assert result == {"error": "draft not found: missing"}
    assert state.drafts == []


def test_updating_a_draft_replaces_it_and_keeps_every_recipient_the_hook_reports() -> None:
    state = capability._mailbox_state("u-update-existing")
    created = json.loads(
        capability._op_create_draft(state, {"recipient_email": "a@x.com", "subject": "Hi"})
    )

    capability._op_update_draft(
        state,
        {
            "draft_id": created["id"],
            "recipient_email": "a@x.com",
            "extra_recipients": ["b@y.com"],
            "subject": "Hello",
        },
    )

    [draft] = state.drafts
    assert (draft["id"], draft["to"], draft["subject"]) == (
        created["id"],
        ["a@x.com", "b@y.com"],
        "Hello",
    )


def test_an_updated_draft_keeps_its_cc_and_bcc_for_a_later_get() -> None:
    state = capability._mailbox_state("u-update-cc")
    created = json.loads(capability._op_create_draft(state, {"recipient_email": "a@x.com"}))

    capability._op_update_draft(
        state,
        {"draft_id": created["id"], "cc": ["b@y.com"], "bcc": ["c@z.com"], "subject": "Hello"},
    )

    fetched = json.loads(capability._op_get_draft(state, {"draft_id": created["id"]}))
    assert (fetched["cc"], fetched["bcc"]) == (["b@y.com"], ["c@z.com"])
