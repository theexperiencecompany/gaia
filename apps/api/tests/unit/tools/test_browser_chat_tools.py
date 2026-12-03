"""Comms' browser tools: which paused step each reaches, whose it must be, and on which turns they act.

Real code over fakeredis; the step is found from the turn's own identity,
never from an id the model wrote.
"""

from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
import pytest

from app.agents.tools import browser_chat_tools as chat_tools
from app.agents.tools.browser_chat_tools import browser_step_done, stop_browser_task
from app.constants.browser import HandoffDecision, HandoffStatus
from app.constants.chat import ConversationSource
from app.schemas.browser import NewHandoff
from app.services.browser.handoff import (
    await_handoff,
    bot_chat_address,
    cancel_handoff,
    create_pending_handoff,
    get_handoff,
    resolve_handoff,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.browser import BrowserHandoffResolved
from tests.helpers import captured_wide_event

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("fake_redis")]

USER = "6812f0b3c9a14e2b7d5a91cc"
CONVERSATION = "conv-1"
REASON = "Sign in to finish the booking"


def _turn(conversation_id: str = CONVERSATION, **extra: Any) -> RunnableConfig:
    return {"configurable": {"thread_id": conversation_id, "user_id": USER, **extra}}


async def _say(chat_tool: BaseTool, args: dict[str, Any], config: RunnableConfig) -> str:
    return str(await chat_tool.ainvoke(args, config=config))


async def _paused(handoff_id: str, reply_to: str, *, user_id: str = USER) -> str:
    await create_pending_handoff(
        handoff_id,
        NewHandoff(user_id=user_id, conversation_id=CONVERSATION, reason=REASON, reply_to=reply_to),
    )
    return handoff_id


class TestBrowserStepDone:
    async def test_a_done_with_a_note_resumes_the_paused_step_carrying_the_note(self) -> None:
        handoff_id = await _paused("h-1", CONVERSATION)

        async with captured_wide_event() as event:
            said = await _say(browser_step_done, {"note": " also grab the photo "}, _turn())

        outcome = await await_handoff(handoff_id, 1)
        assert outcome.status is HandoffStatus.COMPLETED
        assert outcome.message == "also grab the photo"
        assert outcome.redirect is False
        assert said == chat_tools._CONTINUES_WITH_NOTE
        assert event["browser"] == {
            "handoff_id": "h-1",
            "step_done_from_chat": True,
            "redirect": False,
        }

    async def test_a_bare_done_resumes_with_no_note(self) -> None:
        handoff_id = await _paused("h-1", CONVERSATION)

        said = await _say(browser_step_done, {}, _turn())

        outcome = await await_handoff(handoff_id, 1)
        assert (outcome.status, outcome.message) == (HandoffStatus.COMPLETED, None)
        assert said == chat_tools._CONTINUES

    async def test_a_redirect_replaces_the_step_with_the_new_instruction(self) -> None:
        handoff_id = await _paused("h-1", CONVERSATION)

        said = await _say(
            browser_step_done, {"note": "just tell me the headline", "redirect": True}, _turn()
        )

        outcome = await await_handoff(handoff_id, 1)
        assert (outcome.status, outcome.message, outcome.redirect) == (
            HandoffStatus.COMPLETED,
            "just tell me the headline",
            True,
        )
        assert said == chat_tools._REDIRECTED

    async def test_a_redirect_without_the_new_instruction_leaves_the_step_waiting(self) -> None:
        handoff_id = await _paused("h-1", CONVERSATION)

        said = await _say(browser_step_done, {"redirect": True}, _turn())

        record = await get_handoff(handoff_id)
        assert record is not None
        assert record.status is HandoffStatus.PENDING
        assert said == chat_tools._REDIRECT_NEEDS_NOTE

    async def test_a_done_with_nothing_paused_changes_nothing(self) -> None:
        assert await _say(browser_step_done, {}, _turn()) == chat_tools._NOTHING_PAUSED

    async def test_a_step_another_decision_settled_first_reports_how_it_ended(self) -> None:
        await _paused("h-1", CONVERSATION)

        with patch.object(
            chat_tools, "resolve_handoff", AsyncMock(return_value=HandoffStatus.CANCELLED)
        ):
            said = await _say(browser_step_done, {}, _turn())

        assert said == chat_tools._SETTLED_ALREADY.format(status="cancelled")

    async def test_a_done_in_the_dm_resumes_the_step_a_group_run_asked_there(self) -> None:
        handoff_id = await _paused("h-g", bot_chat_address(ConversationSource.TELEGRAM, USER))

        await _say(browser_step_done, {}, _turn("conv-dm", conversation_source="telegram"))

        record = await get_handoff(handoff_id)
        assert record is not None
        assert record.status is HandoffStatus.COMPLETED

    async def test_another_users_paused_step_is_left_alone(self) -> None:
        handoff_id = await _paused("h-1", CONVERSATION, user_id="someone-else")

        assert await _say(browser_step_done, {}, _turn()) == chat_tools._NOTHING_PAUSED

        record = await get_handoff(handoff_id)
        assert record is not None
        assert record.status is HandoffStatus.PENDING

    async def test_a_background_turn_settles_nothing(self) -> None:
        handoff_id = await _paused("h-1", CONVERSATION)

        said = await _say(browser_step_done, {}, _turn(execution_mode="background"))

        assert said == chat_tools._NOT_A_USER_TURN
        record = await get_handoff(handoff_id)
        assert record is not None
        assert record.status is HandoffStatus.PENDING


class TestStopBrowserTask:
    async def test_a_stop_cancels_the_paused_step_and_counts_the_users_cancel(self) -> None:
        handoff_id = await _paused("h-1", CONVERSATION)

        with patch.object(chat_tools, "capture") as capture:
            async with captured_wide_event() as event:
                said = await _say(stop_browser_task, {}, _turn())

        outcome = await await_handoff(handoff_id, 1)
        assert outcome.status is HandoffStatus.CANCELLED
        assert said == chat_tools._STOPPED
        capture.assert_called_once_with(
            UserId(USER), BrowserHandoffResolved(decision="cancel", with_note=False)
        )
        assert event["browser"] == {"handoff_id": "h-1", "stopped_from_chat": True}

    async def test_a_stop_in_the_dm_reaches_the_step_a_group_run_asked_there(self) -> None:
        handoff_id = await _paused("h-g", bot_chat_address(ConversationSource.TELEGRAM, USER))

        await _say(stop_browser_task, {}, _turn("conv-dm", conversation_source="telegram"))

        record = await get_handoff(handoff_id)
        assert record is not None
        assert record.status is HandoffStatus.CANCELLED

    async def test_a_stop_after_the_step_settled_says_how_it_ended(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The user finished the step between the stop finding it and settling it."""
        await _paused("h-1", CONVERSATION)

        async def _finished_first(handoff_id: str) -> HandoffStatus:
            await resolve_handoff(handoff_id, HandoffDecision.CONTINUE, USER)
            return await cancel_handoff(handoff_id)

        monkeypatch.setattr(chat_tools, "cancel_handoff", _finished_first)
        with patch.object(chat_tools, "capture") as capture:
            said = await _say(stop_browser_task, {}, _turn())

        assert said == chat_tools._SETTLED_ALREADY.format(status="completed")
        capture.assert_not_called()

    async def test_a_stop_with_nothing_paused_changes_nothing(self) -> None:
        assert await _say(stop_browser_task, {}, _turn()) == chat_tools._NOTHING_PAUSED

    async def test_another_chats_step_is_out_of_reach(self) -> None:
        handoff_id = await _paused("h-1", "conv-other")

        assert await _say(stop_browser_task, {}, _turn()) == chat_tools._NOTHING_PAUSED
        record = await get_handoff(handoff_id)
        assert record is not None
        assert record.status is HandoffStatus.PENDING

    async def test_a_background_turn_stops_nothing(self) -> None:
        handoff_id = await _paused("h-1", CONVERSATION)

        said = await _say(stop_browser_task, {}, _turn(execution_mode="background"))

        assert said == chat_tools._NOT_A_USER_TURN
        record = await get_handoff(handoff_id)
        assert record is not None
        assert record.status is HandoffStatus.PENDING
