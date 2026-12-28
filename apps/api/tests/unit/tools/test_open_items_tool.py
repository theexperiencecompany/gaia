"""The comms agent's answer_open_item tool hands one checked answer to the item it names in this chat."""

from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel
import pytest

from app.agents.tools import open_items_tool as open_items_tool_module
from app.agents.tools.open_items_tool import (
    ALREADY_RESULT,
    TAKEN_RESULT,
    UNSURE_RESULT,
    answer_open_item,
)
from app.constants.chat import ConversationSource
from app.constants.conversation import LOG_SEQ
from app.models.conversation_log_models import UserMessage
from app.services.hil.answer_check import Justification, SaidTurn
from app.services.hil.errors import OpenItemRefusedError
from app.services.hil.open_items import Answered, AnswerOutcome, ItemAnswer
from tests.helpers import last_await

USER = "507f1f77bcf86cd799439011"
MODULE = "app.agents.tools.open_items_tool"
SAID = SaidTurn(
    message=UserMessage(id="m7", text="yeah reconnect it", surface=ConversationSource.IMESSAGE),
    before=(),
)


def _config(**configurable: str) -> RunnableConfig:
    return {"configurable": {"user_id": USER, **configurable}}


def _chat(*beside: str) -> list[AnyMessage]:
    """Return the turn: a note, the user's message at seq 7, and the step making the answer call."""
    return [
        HumanMessage(content="[You already sent the user this message: Reconnect WHOOP?]"),
        HumanMessage(content="[#7] yeah reconnect it", additional_kwargs={LOG_SEQ: 7}),
        AIMessage(
            content="",
            tool_calls=[
                {"name": "answer_open_item", "args": {}, "id": "tc_answer"},
                *(
                    {"name": name, "args": {"for_messages": [7]}, "id": f"tc_{name}"}
                    for name in beside
                ),
            ],
        ),
    ]


def _args(**overrides: Any) -> dict[str, Any]:
    return {
        "item_id": "q1",
        "user_words": "yeah reconnect it",
        "anchor": "follows",
        "sure": "yes",
        "messages": _chat(),
        **overrides,
    }


async def _call(args: dict[str, Any], config: RunnableConfig | None = None) -> str:
    result = await answer_open_item.ainvoke(
        {"type": "tool_call", "name": "answer_open_item", "id": "tc_answer", "args": args},
        config=config or _config(thread_id="conv-1"),
    )
    return str(result.content)


@pytest.fixture
def said() -> Any:
    with patch(f"{MODULE}.load_said_turn", AsyncMock(return_value=SAID)) as load:
        yield load


@pytest.mark.unit
@pytest.mark.usefixtures("said")
class TestAnswerOpenItem:
    async def test_the_checked_answer_goes_to_the_named_item_and_is_said_back(
        self, said: AsyncMock
    ) -> None:
        taken = Answered(AnswerOutcome.TAKEN, "Reconnect WHOOP?")
        with patch(f"{MODULE}.answer_item", AsyncMock(return_value=taken)) as answer:
            reply = await _call(_args())

        said.assert_awaited_once_with("conv-1", USER, 7)
        answer.assert_awaited_once_with(
            USER,
            "conv-1",
            "q1",
            ItemAnswer(
                why=Justification(user_words="yeah reconnect it", anchor="follows"), sure=True
            ),
            SAID,
        )
        assert "Say back in a few words" in reply and "Reconnect WHOOP?" in reply

    async def test_a_change_and_the_requests_beside_it_travel_with_the_answer(self) -> None:
        taken = Answered(AnswerOutcome.TAKEN, "Email Bob")
        with patch(f"{MODULE}.answer_item", AsyncMock(return_value=taken)) as answer:
            await _call(
                _args(
                    item_id="ap1",
                    decision="approve",
                    change="make it 9am",
                    requests=["add Dune 3"],
                    choice=None,
                    messages=_chat("call_executor"),
                )
            )

        (given,) = [a for a in last_await(answer).args if isinstance(a, ItemAnswer)]
        assert (given.decision, given.change) == ("approve", "make it 9am")
        assert given.why.requests == ("add Dune 3",)
        assert given.why.handing_off is True

    async def test_not_sure_records_nothing_and_says_to_ask(self) -> None:
        unsure = Answered(AnswerOutcome.UNSURE, "Reconnect WHOOP?")
        with patch(f"{MODULE}.answer_item", AsyncMock(return_value=unsure)) as answer:
            reply = await _call(_args(sure="unsure"))

        assert last_await(answer).args[3].sure is False
        assert reply.startswith("Nothing recorded. Ask them")

    async def test_an_item_already_decided_tells_the_agent_nothing_changed(self) -> None:
        already = Answered(AnswerOutcome.ALREADY, "Email Bob")
        with patch(f"{MODULE}.answer_item", AsyncMock(return_value=already)):
            reply = await _call(_args(item_id="ap1", decision="deny"))

        assert "already decided or answered" in reply

    @pytest.mark.regression
    async def test_reasons_that_do_not_hold_come_back_to_the_agent_with_nothing_to_claim(
        self,
    ) -> None:
        """Regression: after a refused "no", the chat agent told the user "Got it, skipping"."""
        refused = OpenItemRefusedError("That isn't recorded: they didn't write that.")
        with patch(f"{MODULE}.answer_item", AsyncMock(side_effect=refused)):
            reply = await _call(_args())

        assert reply == (
            "That isn't recorded: they didn't write that. Nothing changed, so never tell the "
            "user it was done, skipped or approved."
        )

    async def test_a_turn_with_no_user_message_answers_nothing(self, said: AsyncMock) -> None:
        with patch(f"{MODULE}.answer_item", AsyncMock()) as answer:
            reply = await _call(_args(messages=[AIMessage(content="hi")]))

        answer.assert_not_awaited()
        said.assert_not_awaited()
        assert "no message from the user" in reply

    async def test_a_message_missing_from_the_log_answers_nothing(self, said: AsyncMock) -> None:
        said.return_value = None
        with patch(f"{MODULE}.answer_item", AsyncMock()) as answer:
            reply = await _call(_args())

        answer.assert_not_awaited()
        assert "no message from the user" in reply

    async def test_a_run_with_no_chat_answers_nothing(self) -> None:
        with patch(f"{MODULE}.answer_item", AsyncMock()) as answer:
            reply = await _call(_args(), config=_config())

        answer.assert_not_awaited()
        assert (
            reply
            == f"This run has no chat, so there is no item to answer here. {open_items_tool_module.NOTHING_RECORDED}"
        )

    def test_the_model_gives_the_quote_its_reason_and_how_sure_it_is(self) -> None:
        schema = answer_open_item.tool_call_schema
        assert isinstance(schema, type) and issubclass(schema, BaseModel)
        shown = schema.model_json_schema()
        assert set(shown["properties"]) == {
            "item_id",
            "user_words",
            "anchor",
            "sure",
            "requests",
            "message",
            "choice",
            "decision",
            "change",
        }
        assert set(shown["required"]) == {"item_id", "user_words", "anchor", "sure"}


@pytest.mark.unit
@pytest.mark.usefixtures("said")
class TestWhatTheToolReads:
    async def _given(self, **overrides: Any) -> ItemAnswer:
        taken = Answered(AnswerOutcome.TAKEN, "Reconnect WHOOP?")
        with patch(f"{MODULE}.answer_item", AsyncMock(return_value=taken)) as answer:
            await _call(_args(**overrides))
        given = last_await(answer).args[3]
        assert isinstance(given, ItemAnswer)
        return given

    async def test_the_choice_they_picked_travels_with_the_answer(self) -> None:
        assert (await self._given(choice="Work")).why.choice == "Work"

    async def test_a_hand_off_in_an_earlier_step_is_not_this_ones(self) -> None:
        earlier = AIMessage(
            content="",
            tool_calls=[{"name": "call_executor", "args": {"for_messages": [7]}, "id": "tc_old"}],
        )
        later = ToolMessage(content="Handed off.", tool_call_id="tc_other")
        messages = [earlier, *_chat(), later]
        assert (await self._given(messages=messages)).why.handing_off is False

    async def test_a_hand_off_in_this_step_is_seen_past_later_results(self) -> None:
        messages = [*_chat("call_executor"), ToolMessage(content="ok", tool_call_id="tc_x")]
        assert (await self._given(messages=messages)).why.handing_off is True

    async def test_with_no_step_making_this_call_nothing_is_handed_off(self) -> None:
        assert (await self._given(messages=_chat()[:2])).why.handing_off is False

    async def test_the_users_message_is_read_past_notes_logged_after_it(
        self, said: AsyncMock
    ) -> None:
        note = HumanMessage(content="[A note]", additional_kwargs={LOG_SEQ: 8})
        unlogged = HumanMessage(content="[#9] typed but not logged")
        await self._given(messages=[*_chat(), note, unlogged])
        said.assert_awaited_once_with("conv-1", USER, 7)

    async def test_each_outcome_reads_whole(self) -> None:
        for outcome, wording in [
            (AnswerOutcome.TAKEN, TAKEN_RESULT),
            (AnswerOutcome.TAKEN_FOR_CHAT, open_items_tool_module.TAKEN_FOR_CHAT_RESULT),
            (AnswerOutcome.UNSURE, UNSURE_RESULT),
            (AnswerOutcome.ALREADY, ALREADY_RESULT),
        ]:
            answered = Answered(outcome, "Reconnect WHOOP?")
            with patch(f"{MODULE}.answer_item", AsyncMock(return_value=answered)):
                assert await _call(_args()) == wording.format(summary="Reconnect WHOOP?")

    async def test_no_user_message_reads_whole(self) -> None:
        reply = await _call(_args(messages=[AIMessage(content="hi")]))
        assert reply == (
            f"There's no message from the user in this turn to read an answer from. {open_items_tool_module.NOTHING_RECORDED}"
        )


@pytest.mark.unit
@pytest.mark.usefixtures("said")
class TestTheMessageItAnswers:
    """Review on #2278: with two messages batched in one turn, the newest one was always read."""

    def _two_messages(self) -> list[AnyMessage]:
        return [
            HumanMessage(content="[#7] yeah reconnect it", additional_kwargs={LOG_SEQ: 7}),
            HumanMessage(content="[#8] add Dune to my calendar", additional_kwargs={LOG_SEQ: 8}),
            AIMessage(
                content="", tool_calls=[{"name": "answer_open_item", "args": {}, "id": "tc_answer"}]
            ),
        ]

    async def test_the_named_message_is_the_one_read(self, said: AsyncMock) -> None:
        taken = Answered(AnswerOutcome.TAKEN, "Reconnect WHOOP?")
        with patch(f"{MODULE}.answer_item", AsyncMock(return_value=taken)):
            await _call(_args(message=7, messages=self._two_messages()))

        said.assert_awaited_once_with("conv-1", USER, 7)

    async def test_with_no_message_named_the_newest_is_read(self, said: AsyncMock) -> None:
        taken = Answered(AnswerOutcome.TAKEN, "Reconnect WHOOP?")
        with patch(f"{MODULE}.answer_item", AsyncMock(return_value=taken)):
            await _call(_args(messages=self._two_messages()))

        said.assert_awaited_once_with("conv-1", USER, 8)

    async def test_a_message_not_in_this_turn_is_refused(self, said: AsyncMock) -> None:
        with patch(f"{MODULE}.answer_item", AsyncMock()) as answer:
            reply = await _call(_args(message=3, messages=self._two_messages()))

        answer.assert_not_awaited()
        said.assert_not_awaited()
        assert reply == (
            f"#3 isn't one of the user's messages in this turn: name #7 or #8. {open_items_tool_module.NOTHING_RECORDED}"
        )


@pytest.mark.unit
@pytest.mark.usefixtures("said")
class TestAHandOffCoversItsOwnMessages:
    """Review on #2278: a hand-off for #8 made the answer from #7 look like it handed off too."""

    async def _handing_off(self, for_messages: list[int]) -> bool:
        messages: list[AnyMessage] = [
            HumanMessage(content="[#7] yeah reconnect it", additional_kwargs={LOG_SEQ: 7}),
            HumanMessage(content="[#8] add Dune to my calendar", additional_kwargs={LOG_SEQ: 8}),
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "answer_open_item", "args": {}, "id": "tc_answer"},
                    {
                        "name": "call_executor",
                        "args": {"task": "add Dune", "for_messages": for_messages},
                        "id": "tc_exec",
                    },
                ],
            ),
        ]
        taken = Answered(AnswerOutcome.TAKEN, "Reconnect WHOOP?")
        with patch(f"{MODULE}.answer_item", AsyncMock(return_value=taken)) as answer:
            await _call(_args(message=7, messages=messages))
        return bool(last_await(answer).args[3].why.handing_off)

    async def test_a_hand_off_for_another_message_is_not_this_answers(self) -> None:
        assert await self._handing_off([8]) is False

    async def test_a_hand_off_for_this_message_is(self) -> None:
        assert await self._handing_off([7, 8]) is True

    async def test_only_a_hand_off_counts_not_another_call_naming_the_message(self) -> None:
        messages: list[AnyMessage] = [
            HumanMessage(content="[#7] yeah reconnect it", additional_kwargs={LOG_SEQ: 7}),
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "answer_open_item", "args": {}, "id": "tc_answer"},
                    {"name": "answered", "args": {"for_messages": [7]}, "id": "tc_other"},
                ],
            ),
        ]
        taken = Answered(AnswerOutcome.TAKEN, "Reconnect WHOOP?")
        with patch(f"{MODULE}.answer_item", AsyncMock(return_value=taken)) as answer:
            await _call(_args(messages=messages))
        assert last_await(answer).args[3].why.handing_off is False


@pytest.mark.unit
@pytest.mark.regression
class TestAnswerOpenItemContractClarity:
    """Regression: over-compressed tool schema let Comms pass a Gmail draft id to answer_open_item."""

    def test_schema_restricts_to_open_items_and_excludes_email_drafts(self) -> None:
        desc = (answer_open_item.description or "").lower()
        assert "open items" in desc
        assert "workflow draft" in desc
        assert "email draft" in desc or "gmail" in desc
        assert "call_executor" in desc

        args_schema = answer_open_item.args_schema
        assert isinstance(args_schema, type) and issubclass(args_schema, BaseModel)
        props = args_schema.model_json_schema()["properties"]
        item_id_desc = str(props["item_id"].get("description", "")).lower()
        decision_desc = str(props["decision"].get("description", "")).lower()
        assert "open items" in item_id_desc
        assert "email draft" in item_id_desc
        assert "workflow draft" in decision_desc
