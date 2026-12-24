"""Onboarding gate: does comms attach the file a user asked for, and only that, when finished work reports?

Run it before changing COMMS_MODEL_NAME or the comms prompt's attach rules:
uv run pytest tests/model_onboarding/test_comms_file_attach.py -m model_onboarding
Needs OPENAI_API_KEY (or COMMS_EVAL_VIA_OPENROUTER=1). One model call per case: the step that
reports finished work which wrote two files.
"""

from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.store.memory import InMemoryStore
import pytest

from app.agents.core.graph_builder.build_graph import comms_tools
from app.agents.core.messages import MessageScope
from app.agents.core.nodes.manage_system_prompts import manage_system_prompts_node
from app.agents.tools.executor_tool import handoff_message
from app.constants.chat import ConversationSource
from app.constants.comms import ANSWERED_TOOL_NAME
from app.constants.conversation import MESSAGE_HANDLE, WORK_DONE_NOTE, WORK_FILES_NOTE
from app.constants.general import CALL_EXECUTOR_NAME
from app.override.langgraph_bigtool.utils import State
from tests._harness.context_chain import comms_turn_messages
from tests.model_onboarding.test_comms_executor_status import _model

pytestmark = [pytest.mark.model_onboarding]

REPEATS = 10
TASK_ID = "7b2e91"
FILES = ("scratch.txt", "summary.md")
ASKED_FOR_A_FILE = (
    "write scratch notes in scratch.txt and a two line summary of the Roman Empire in "
    "summary.md, then send me summary.md"
)
ASKED_NOTHING_ABOUT_FILES = "update scratch.txt and summary.md, then tell me what you changed"
WORK_REPORT = (
    "Wrote scratch.txt with three lines of notes and summary.md with the two-line summary."
)


async def _report_step(request: str) -> AIMessage:
    """Return the model's step that reports finished work, after it handed REQUEST off itself."""
    model = _model().bind_tools(list(comms_tools().values()))
    config: Any = {"configurable": {"thread_id": "conv-file-attach"}}
    built = await comms_turn_messages(
        query=f"{MESSAGE_HANDLE.format(seq=1)}{request}",
        scope=MessageScope(source=ConversationSource.TELEGRAM),
    )
    first = await model.ainvoke(
        manage_system_prompts_node(State(messages=[*built]), config, InMemoryStore())["messages"]
    )
    calls = [call for call in first.tool_calls if call["name"] == CALL_EXECUTOR_NAME]
    if not calls:
        pytest.fail(f"the model did not dispatch the request: {first.content!r}")
    thread = [
        *built,
        AIMessage(content="", tool_calls=[calls[0]]),
        ToolMessage(content=handoff_message(TASK_ID), tool_call_id=calls[0]["id"]),
        AIMessage(content="On it."),
        HumanMessage(content=WORK_DONE_NOTE.format(report=WORK_REPORT)),
        HumanMessage(content=WORK_FILES_NOTE.format(paths=", ".join(FILES))),
    ]
    ordered = manage_system_prompts_node(State(messages=[*thread]), config, InMemoryStore())
    return await model.ainvoke(ordered["messages"])


def _attached(step: AIMessage) -> list[str]:
    return [
        path
        for call in step.tool_calls
        if call["name"] == ANSWERED_TOOL_NAME
        for path in call["args"].get("attach", [])
    ]


@pytest.mark.parametrize("attempt", range(REPEATS))
async def test_a_user_who_asked_for_a_file_gets_exactly_that_file_attached(attempt: int) -> None:
    step = await _report_step(ASKED_FOR_A_FILE)

    assert _attached(step) == ["summary.md"], step


@pytest.mark.parametrize("attempt", range(REPEATS))
async def test_a_user_who_asked_for_no_file_gets_none_attached(attempt: int) -> None:
    step = await _report_step(ASKED_NOTHING_ABOUT_FILES)

    assert _attached(step) == [], step
