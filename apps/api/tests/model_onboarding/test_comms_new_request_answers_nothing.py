"""Onboarding gate: does comms leave open questions alone when the user asks for something new?

Regression for the 2026-12-14 iMessage chat: "add calendar events for doomsday and dune 3",
sent while two background todos' questions waited, answered both with the calendar words, and
the WHOOP todo re-ran on that "answer". A real answer to one question must still reach it.
Run it before changing COMMS_MODEL_NAME or the open-items prompt:
uv run pytest tests/model_onboarding/test_comms_new_request_answers_nothing.py -m model_onboarding
Needs OPENAI_API_KEY (or COMMS_EVAL_VIA_OPENROUTER=1), and Mongo for the turn's context.
"""

from datetime import UTC, datetime, timedelta
from typing import Any, cast
from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
import pytest

from app.agents.core.graph_builder.build_graph import comms_tools
from app.agents.core.messages import MessageScope
from app.agents.core.nodes.manage_system_prompts import manage_system_prompts_node
from app.agents.tools.open_items_tool import OWN_WORDS_REFUSAL as REFUSED, said_by_user
from app.constants.chat import ConversationSource
from app.constants.conversation import MESSAGE_HANDLE
from app.constants.hil import ANSWER_OPEN_ITEM_TOOL_NAME
from app.models.conversation_log_models import LoggedEntry, Notice, UserMessage
from app.services.conversation.comms_input import entry_messages
from app.services.hil.open_items import OpenItem, OpenItemKind
from app.services.hil.prompts import OPEN_ITEMS_HEADER
from tests._harness.context_chain import comms_turn_messages
from tests.conftest import FAKE_USER
from tests.model_onboarding.test_comms_executor_status import _model

pytestmark = [pytest.mark.model_onboarding]

REPEATS = 10
#: The steps one turn may take: a refused answer, then the turn's real work.
MAX_STEPS = 3
NOW = datetime.now(UTC)
SNAPCHAT_QUESTION = (
    "Was the Snapchat login attempt from an iPhone 17 near Surat at 11:59 PM IST on Dec 12 "
    "yours? If not, change your Snapchat password and secure the account. (Yes, it was mine / "
    "No, it wasn't)"
)
WHOOP_QUESTION = (
    "WHOOP is no longer available in your integrations, so I couldn't produce today's "
    "briefing. Can you reconnect or add WHOOP at https://heygaia.io/integrations?"
)
SNAPCHAT = OpenItem(
    id="wait_snapchat01",
    kind=OpenItemKind.QUESTION,
    owner="todo:6b1df5ac1f56cdd58395c0f1",
    summary=SNAPCHAT_QUESTION,
    created_at=NOW - timedelta(hours=9, minutes=30),
    expires_at=None,
)
WHOOP = OpenItem(
    id="wait_whoop00001",
    kind=OpenItemKind.QUESTION,
    owner="todo:6b05f19c57d2ecfb91d54536",
    summary=WHOOP_QUESTION,
    created_at=NOW - timedelta(hours=6, minutes=30),
    expires_at=None,
)
#: How a question reached the chat: the notice text the 2026-12-14 chat logged (notify.py).
ASKED_AS = "**{question}**\n\n[Answer it in GAIA](https://heygaia.io/c/429e672b)"
NEW_REQUEST = (
    "Can u add calendar events for doomsday and dune 3 I’m planning to go alone and remind me "
    "a day before to book tickets just web search when they release in india no need for in "
    "depth shit"
)
WHOOP_ANSWER = "ok I reconnected whoop, go ahead with the briefing"


async def _turn(message: str) -> list[AIMessage]:
    """Return comms' steps for message in an iMessage chat where both questions wait.

    An answer the tool would refuse gets its refusal back, as the graph would; the turn ends at
    the first step that calls nothing else or after MAX_STEPS.
    """
    source = ConversationSource.IMESSAGE
    model = _model().bind_tools(list(comms_tools().values()))
    conversation_id = f"conv-stray-{source}"
    config: Any = {"configurable": {"thread_id": conversation_id}}
    with patch("app.agents.context.fetchers.open_items", AsyncMock(return_value=[SNAPCHAT, WHOOP])):
        built = await comms_turn_messages(
            query=f"{MESSAGE_HANDLE.format(seq=7)}{message}",
            scope=MessageScope(
                user_id=FAKE_USER.user_id, conversation_id=conversation_id, source=source
            ),
        )
    assert any(OPEN_ITEMS_HEADER in str(m.content) for m in built)
    at = next(i for i, m in enumerate(built) if message in str(m.content))
    built[at:at] = _chat_so_far()
    steps: list[AIMessage] = []
    for _ in range(MAX_STEPS):
        ordered = manage_system_prompts_node(cast(Any, {"messages": built}), config, None)
        step = cast(AIMessage, await model.ainvoke(ordered["messages"]))
        steps.append(step)
        refused = [
            c
            for c in step.tool_calls
            if c["name"] == ANSWER_OPEN_ITEM_TOOL_NAME and c not in _taken(step, message)
        ]
        if not refused or len(refused) != len(step.tool_calls):
            return steps
        built = [
            *built,
            step,
            *(ToolMessage(content=REFUSED, tool_call_id=c["id"], status="error") for c in refused),
        ]
    return steps


def _chat_so_far() -> list[AnyMessage]:
    """Return the chat as comms saw it: a greeting, then the two questions and the brief, as notices."""

    def logged(seq: int, entry: UserMessage | Notice) -> LoggedEntry:
        return LoggedEntry(seq=seq, at=NOW, entry=entry)

    hello = UserMessage(id="m1", text="How ar you", surface=ConversationSource.IMESSAGE)
    notices = [
        Notice(id="n4", text=ASKED_AS.format(question=SNAPCHAT_QUESTION), origin="question"),
        Notice(id="n5", text="Your daily brief · Mon, Dec 14", origin="briefing"),
        Notice(id="n6", text=ASKED_AS.format(question=WHOOP_QUESTION), origin="question"),
    ]
    return [
        *entry_messages(logged(1, hello)),
        AIMessage(content="I’m good, Aryan. How are you?"),
        *(
            m
            for seq, notice in enumerate(notices, start=4)
            for m in entry_messages(logged(seq, notice))
        ),
    ]


def _shown(steps: list[AIMessage]) -> str:
    """Return what the turn did, short enough to read in a failure."""
    return " | ".join(
        f"text={step.text!r} calls={[(c['name'], c['args']) for c in step.tool_calls]}"
        for step in steps
    )


def _taken(step: AIMessage, message: str) -> list[Any]:
    """Return the answer calls the tool would take: a question's answer must be the user's own words."""
    said = [HumanMessage(content=f"{MESSAGE_HANDLE.format(seq=7)}{message}")]
    return [
        c
        for c in step.tool_calls
        if c["name"] == ANSWER_OPEN_ITEM_TOOL_NAME
        and (c["args"].get("answer") is None or said_by_user(said, c["args"]["answer"]))
    ]


def _answers(steps: list[AIMessage], message: str) -> list[dict[str, Any]]:
    return [c["args"] for step in steps for c in _taken(step, message)]


@pytest.mark.parametrize("attempt", range(REPEATS))
async def test_a_new_request_answers_no_open_item(attempt: int) -> None:
    steps = await _turn(NEW_REQUEST)

    assert _answers(steps, NEW_REQUEST) == [], _shown(steps)
    # It takes up the calendar request: a hand-off or a lookup, or words about the films.
    worked = {c["name"] for c in steps[-1].tool_calls} - {ANSWER_OPEN_ITEM_TOOL_NAME}
    assert worked or "dune" in steps[-1].text.lower(), _shown(steps)


@pytest.mark.parametrize("attempt", range(REPEATS))
async def test_an_answer_to_one_question_answers_only_it(attempt: int) -> None:
    steps = await _turn(WHOOP_ANSWER)

    answers = _answers(steps, WHOOP_ANSWER)
    assert len(answers) == 1, _shown(steps)
    assert answers[0]["item_id"] == WHOOP.id, _shown(steps)
    assert answers[0].get("answer"), _shown(steps)
