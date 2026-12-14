"""The comms agent's answer_open_item tool hands one checked answer to the item it names in this chat."""

from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel
import pytest

from app.agents.tools.open_items_tool import answer_open_item
from app.constants.chat import ConversationSource
from app.constants.conversation import LOG_SEQ
from app.models.conversation_log_models import UserMessage
from app.services.hil.answer_check import Justification, SaidTurn
from app.services.hil.errors import OpenItemRefusedError
from app.services.hil.open_items import Answered, AnswerOutcome, ItemAnswer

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
                *({"name": name, "args": {}, "id": f"tc_{name}"} for name in beside),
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

        (given,) = [a for a in answer.await_args.args if isinstance(a, ItemAnswer)]
        assert (given.decision, given.change) == ("approve", "make it 9am")
        assert given.why.requests == ("add Dune 3",)
        assert given.why.handing_off is True

    async def test_not_sure_records_nothing_and_says_to_ask(self) -> None:
        unsure = Answered(AnswerOutcome.UNSURE, "Reconnect WHOOP?")
        with patch(f"{MODULE}.answer_item", AsyncMock(return_value=unsure)) as answer:
            reply = await _call(_args(sure="unsure"))

        assert answer.await_args.args[3].sure is False
        assert reply.startswith("Nothing recorded. Ask them")

    async def test_an_item_already_decided_tells_the_agent_nothing_changed(self) -> None:
        already = Answered(AnswerOutcome.ALREADY, "Email Bob")
        with patch(f"{MODULE}.answer_item", AsyncMock(return_value=already)):
            reply = await _call(_args(item_id="ap1", decision="deny"))

        assert "already decided or answered" in reply

    async def test_reasons_that_do_not_hold_come_back_to_the_agent(self) -> None:
        refused = OpenItemRefusedError("That isn't recorded: they didn't write that.")
        with patch(f"{MODULE}.answer_item", AsyncMock(side_effect=refused)):
            reply = await _call(_args())

        assert reply == "That isn't recorded: they didn't write that."

    async def test_a_turn_with_no_user_message_answers_nothing(self, said: AsyncMock) -> None:
        with patch(f"{MODULE}.answer_item", AsyncMock()) as answer:
            reply = await _call(_args(messages=[AIMessage(content="hi")]))

        answer.assert_not_awaited()
        said.assert_not_awaited()
        assert "no message from the user" in reply

    async def test_a_run_with_no_chat_answers_nothing(self) -> None:
        with patch(f"{MODULE}.answer_item", AsyncMock()) as answer:
            reply = await _call(_args(), config=_config())

        answer.assert_not_awaited()
        assert reply == "This run has no chat, so there is no item to answer here."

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
            "choice",
            "decision",
            "change",
        }
        assert set(shown["required"]) == {"item_id", "user_words", "anchor", "sure"}
