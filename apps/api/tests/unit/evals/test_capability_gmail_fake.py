"""The capability eval's fake Gmail hands a draft call what production hands it: Gmail's ids plus GAIA's hook."""

import json
from unittest.mock import MagicMock, patch

from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import StructuredTool
from scripts.evals.suites import capability

USER_ID = "u-fake-gmail"


async def test_a_fake_draft_runs_gaias_hooks_so_the_agent_sees_what_it_saved() -> None:
    tool = capability._make_gmail_tool("GMAIL_CREATE_EMAIL_DRAFT")
    assert isinstance(tool, StructuredTool)
    config = RunnableConfig(configurable={"user_id": USER_ID})
    with patch(
        "app.services.composio.hooks.gmail_hooks.current_stream_writer",
        return_value=MagicMock(),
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
    assert result["data"]["saved"] == {
        "to": ["priya@northwind.io"],
        "cc": [],
        "bcc": [],
        "subject": "Monday prep",
        "body": "Hi Priya, I can't make Monday.",
    }
    [draft] = capability._mailbox_state(USER_ID).drafts
    assert draft["id"] == result["data"]["id"]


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
