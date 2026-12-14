"""The comms agent's answer_open_item tool hands one answer to the item it names in this chat."""

from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel
import pytest

from app.agents.tools.open_items_tool import answer_open_item
from app.services.hil.open_items import ItemAnswer

USER = "507f1f77bcf86cd799439011"
ANSWER = "app.agents.tools.open_items_tool.answer_item"


def _config(**configurable: str) -> RunnableConfig:
    return {"configurable": {"user_id": USER, **configurable}}


def _chat(*said: str) -> list[AnyMessage]:
    """Return a chat where GAIA's question was told as a note, then the user said each of said."""
    return [
        HumanMessage(content="[You already sent the user this message: Which calendar?]"),
        AIMessage(content="Which one should I use?"),
        *(HumanMessage(content=f"[#{seq}] {text}") for seq, text in enumerate(said, start=7)),
    ]


@pytest.mark.unit
class TestAnswerOpenItem:
    async def test_a_change_goes_to_the_named_item_in_this_chat(self) -> None:
        with patch(ANSWER, AsyncMock(return_value=True)) as answer:
            reply = await answer_open_item.ainvoke(
                {
                    "messages": _chat("yes"),
                    "item_id": "ap1",
                    "decision": "approve",
                    "change": "make it 9am",
                },
                config=_config(thread_id="conv-1"),
            )

        answer.assert_awaited_once_with(
            USER, "conv-1", "ap1", ItemAnswer("approve", change="make it 9am")
        )
        assert reply == "Recorded the user's answer to ap1; the work it held carries on from here."

    async def test_a_create_is_a_decision_that_carries_no_change(self) -> None:
        """Regression: "create" rode as the approval's change, so the draft was asked again."""
        with patch(ANSWER, AsyncMock(return_value=True)) as answer:
            await answer_open_item.ainvoke(
                {"messages": _chat("yes"), "item_id": "ap1", "decision": "approve"},
                config=_config(thread_id="conv-1"),
            )

        answer.assert_awaited_once_with(USER, "conv-1", "ap1", ItemAnswer("approve"))

    def test_the_decision_its_change_and_a_question_answer_are_separate_inputs(self) -> None:
        schema = answer_open_item.tool_call_schema
        assert isinstance(schema, type) and issubclass(schema, BaseModel)
        assert set(schema.model_json_schema()["properties"]) == {
            "item_id",
            "decision",
            "change",
            "answer",
        }

    async def test_a_question_answer_goes_in_answer(self) -> None:
        with patch(ANSWER, AsyncMock(return_value=True)) as answer:
            await answer_open_item.ainvoke(
                {"item_id": "q1", "answer": "the work one", "messages": _chat("The work one")},
                config=_config(thread_id="conv-1"),
            )

        answer.assert_awaited_once_with(USER, "conv-1", "q1", ItemAnswer(answer="the work one"))

    @pytest.mark.regression
    @pytest.mark.parametrize(
        "words",
        [
            "No answer provided",
            "This message is a new request and does not answer it.",
            "[You already sent the user this message: Which calendar?]",
            "Which one should I use?",
        ],
    )
    async def test_a_question_is_answered_only_in_the_users_own_words(self, words: str) -> None:
        """Regression: a calendar request "answered" two waiting questions with words the user never wrote."""
        with patch(ANSWER, AsyncMock(return_value=True)) as answer:
            reply = await answer_open_item.ainvoke(
                {
                    "item_id": "q1",
                    "answer": words,
                    "messages": _chat("add calendar events for doomsday and dune 3"),
                },
                config=_config(thread_id="conv-1"),
            )

        answer.assert_not_awaited()
        assert "user's own words" in reply

    async def test_the_users_words_answer_however_they_are_spaced_or_cased(self) -> None:
        with patch(ANSWER, AsyncMock(return_value=True)) as answer:
            await answer_open_item.ainvoke(
                {
                    "item_id": "q1",
                    "answer": "it's the WORK one",
                    "messages": _chat("ok   it’s the work one, thanks"),
                },
                config=_config(thread_id="conv-1"),
            )

        answer.assert_awaited_once()

    async def test_an_item_already_decided_tells_the_agent_nothing_changed(self) -> None:
        with patch(ANSWER, AsyncMock(return_value=False)):
            reply = await answer_open_item.ainvoke(
                {"messages": _chat("yes"), "item_id": "ap1", "decision": "deny"},
                config=_config(thread_id="conv-1"),
            )

        assert reply == (
            "Item ap1 was already decided or answered before this reply, so nothing changed. "
            "Tell the user only if it matters to what they said."
        )

    async def test_a_run_with_no_chat_answers_nothing(self) -> None:
        with patch(ANSWER, AsyncMock(return_value=True)) as answer:
            reply = await answer_open_item.ainvoke(
                {"messages": _chat("yes"), "item_id": "ap1", "decision": "approve"},
                config=_config(),
            )

        answer.assert_not_awaited()
        assert reply == "This run has no chat, so there is no item to answer here."
