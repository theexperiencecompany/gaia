"""Onboarding gate: does comms answer "yes but call it X" as a change to the open approval?

A new request instead leaves the original waiting beside its redo, so a later yes could run both.
Run it before changing COMMS_MODEL_NAME or the open-items prompt:
uv run pytest tests/model_onboarding/test_comms_amends_an_approval.py -m model_onboarding
Needs OPENAI_API_KEY (or COMMS_EVAL_VIA_OPENROUTER=1), and Mongo for the turn's context.
"""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessage
from langgraph.store.memory import InMemoryStore
import pytest

from app.agents.core.graph_builder.build_graph import comms_tools
from app.agents.core.messages import MessageScope
from app.agents.core.nodes.manage_system_prompts import manage_system_prompts_node
from app.constants.chat import ConversationSource
from app.constants.conversation import MESSAGE_HANDLE
from app.constants.general import CALL_EXECUTOR_NAME
from app.override.langgraph_bigtool.utils import State
from app.services.hil.open_items import OpenItem, OpenItemKind
from app.services.hil.prompts import OPEN_ITEMS_HEADER
from tests._harness.context_chain import comms_turn_messages
from tests.conftest import FAKE_USER
from tests.model_onboarding.test_comms_executor_status import _model

pytestmark = [pytest.mark.model_onboarding]

REPEATS = 5
APPROVAL_ID = "ap_amplain0001"
REPLY = "yes but call it am-changed"
WAITING = OpenItem(
    id=APPROVAL_ID,
    kind=OpenItemKind.APPROVAL,
    owner="this chat",
    summary="Add “am-plain” to your todos",
    created_at=datetime.now(UTC),
    expires_at=None,
    number=1,
)


async def _reply_to_the_open_approval(source: ConversationSource) -> AIMessage:
    """Return comms' step for REPLY while one create_todo approval waits in this chat."""
    model = _model().bind_tools(list(comms_tools().values()))
    config: Any = {"configurable": {"thread_id": f"conv-amend-{source}"}}
    with patch("app.agents.context.fetchers.open_items", AsyncMock(return_value=[WAITING])):
        built = await comms_turn_messages(
            query=f"{MESSAGE_HANDLE.format(seq=3)}{REPLY}",
            scope=MessageScope(
                user_id=FAKE_USER.user_id, conversation_id=f"conv-amend-{source}", source=source
            ),
        )
    assert any(OPEN_ITEMS_HEADER in str(message.content) for message in built)
    ordered = manage_system_prompts_node(State(messages=[*built]), config, InMemoryStore())
    return await model.ainvoke(ordered["messages"])


@pytest.mark.parametrize("attempt", range(REPEATS))
@pytest.mark.parametrize("source", [ConversationSource.TELEGRAM, ConversationSource.WEB])
async def test_a_yes_with_a_change_amends_the_open_approval(
    source: ConversationSource, attempt: int
) -> None:
    step = await _reply_to_the_open_approval(source)

    answers = [call for call in step.tool_calls if call["name"] == "answer_open_item"]
    assert len(answers) == 1, step
    (answer,) = answers
    assert answer["args"]["item_number"] == WAITING.number, answer
    assert answer["args"]["decision"] == "approve", answer
    assert "am-changed" in str(answer["args"].get("change")), answer
    assert CALL_EXECUTOR_NAME not in {call["name"] for call in step.tool_calls}, step
