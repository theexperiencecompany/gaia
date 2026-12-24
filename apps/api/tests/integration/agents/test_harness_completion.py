"""Harness-owned completion: the executor cannot silently quit early.

A refused stop goes back to work with the gate's reason; nothing counts the refusals,
since the subagent runner's stuck signals end a run that keeps trying.
"""

from __future__ import annotations

from uuid import uuid4

from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver
from langgraph.store.memory import InMemoryStore
import pytest

from app.agents.prompts.task_run_prompts import TASK_WAKES_AGAIN_BRIEF
from app.constants.agents import (
    AgentTag,
    leading_agent_tag,
)
from app.constants.general import FINISH_TASK_NAME
from app.override.langgraph_bigtool.agent_config import (
    AgentConfig,
    HookConfig,
    ToolRetrievalConfig,
)
from app.override.langgraph_bigtool.create_agent import create_agent
from tests.helpers import create_fake_llm, create_fake_llm_with_tool_calls


@tool
def lookup(query: str) -> str:
    """Look up a value."""
    return f"result for {query}"


def _compile(llm, *, require_finish_to_end: bool):
    builder = create_agent(
        llm=llm,
        tool_registry={"lookup": lookup},
        tools_config=ToolRetrievalConfig(
            disable_retrieve_tools=True,
            initial_tool_ids=["lookup"],
        ),
        hooks_config=HookConfig(require_finish_to_end=require_finish_to_end),
        agent_config=AgentConfig(agent_name="executor_agent"),
    )
    return builder.compile(checkpointer=MemorySaver(), store=InMemoryStore())


def _nudges(messages) -> list:
    """Return the gate's refusals of a plain-text stop."""
    return [
        m
        for m in messages
        if isinstance(m, HumanMessage) and leading_agent_tag(str(m.content)) is AgentTag.FINISH_GATE
    ]


@pytest.mark.integration
class TestHarnessCompletion:
    async def test_an_open_work_list_item_sends_the_stop_back_by_name(self):
        """Plain-text stop with a pending todo → sent back naming it, until the run ends some other way."""
        later = {
            "name": FINISH_TASK_NAME,
            "args": {
                "result": "Could not archive the promos.",
                "outcome": "schedule",
                "record": {"log": "Archived nothing", "now_true": "The promos are still there."},
            },
            "id": "f1",
            "type": "tool_call",
        }
        llm = create_fake_llm_with_tool_calls(["On it.", later])
        graph = _compile(llm, require_finish_to_end=True)

        result = await graph.ainvoke(
            {
                # A todo that wakes GAIA again on its own: its run may end on schedule with no work.
                "messages": [HumanMessage(content=f"triage my inbox\n\n{TASK_WAKES_AGAIN_BRIEF}")],
                "todos": [
                    {
                        "id": "t1",
                        "content": "archive promos",
                        "status": "pending",
                        "created_at": "2026-01-01T00:00:00",
                    }
                ],
            },
            config={"configurable": {"thread_id": str(uuid4())}},
        )

        [refusal] = _nudges(result["messages"])
        assert "work-list items are still open: archive promos" in str(refusal.content)
        final = result["messages"][-1]
        assert isinstance(final, ToolMessage)
        assert final.content == "Could not archive the promos."

    async def test_no_nudge_when_enough_tools_used(self):
        """Real completed tool work with no pending todos ends normally, no nudge tax."""
        c1 = {"name": "lookup", "args": {"query": "a"}, "id": "c1", "type": "tool_call"}
        c2 = {"name": "lookup", "args": {"query": "b"}, "id": "c2", "type": "tool_call"}
        llm = create_fake_llm_with_tool_calls([c1, c2, "Done."])
        graph = _compile(llm, require_finish_to_end=True)

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="look up a and b")]},
            config={"configurable": {"thread_id": str(uuid4())}},
        )

        assert _nudges(result["messages"]) == [], "a thorough run must not be nudged"
        assert result["messages"][-1].content == "Done."

    async def test_stopping_with_no_real_work_is_nudged(self):
        """A plain-text stop with no completed tool call must be nudged, not accepted verbatim."""
        # The model quits immediately; after the nudge it works and finishes.
        c2 = {"name": "lookup", "args": {"query": "y"}, "id": "c2", "type": "tool_call"}
        c3 = {"name": "lookup", "args": {"query": "z"}, "id": "c3", "type": "tool_call"}
        llm = create_fake_llm_with_tool_calls(["All set.", c2, c3, "Done thoroughly."])
        graph = _compile(llm, require_finish_to_end=True)

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="dig into x")]},
            config={"configurable": {"thread_id": str(uuid4())}},
        )

        assert len(_nudges(result["messages"])) == 1
        assert result["messages"][-1].content == "Done thoroughly."
        assert sum(1 for m in result["messages"] if isinstance(m, ToolMessage)) >= 2, (
            "after the nudge the model should have dug further"
        )

    async def test_reply_promising_future_work_is_nudged(self):
        """A stop that promises more work ("hang tight") is never a valid ending."""
        c1 = {"name": "lookup", "args": {"query": "mail"}, "id": "c1", "type": "tool_call"}
        c2 = {"name": "lookup", "args": {"query": "more"}, "id": "c2", "type": "tool_call"}
        llm = create_fake_llm_with_tool_calls(
            [
                c1,
                c2,
                "Got 29 messages so far, still digging for the earlier ones, hang tight.",
                "Here is everything I could get; the older range failed to fetch.",
            ]
        )
        graph = _compile(llm, require_finish_to_end=True)

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="this week's emails")]},
            config={"configurable": {"thread_id": str(uuid4())}},
        )

        assert len(_nudges(result["messages"])) == 1
        assert "hang tight" not in result["messages"][-1].content

    async def test_comms_style_agent_ends_on_plain_text(self):
        """require_finish_to_end=False (comms) ends on plain text even with a pending todo."""
        llm = create_fake_llm(["hey, what's up?"])
        graph = _compile(llm, require_finish_to_end=False)

        result = await graph.ainvoke(
            {
                "messages": [HumanMessage(content="hi")],
                "todos": [
                    {
                        "id": "t1",
                        "content": "x",
                        "status": "pending",
                        "created_at": "2026-01-01T00:00:00",
                    }
                ],
            },
            config={"configurable": {"thread_id": str(uuid4())}},
        )

        assert _nudges(result["messages"]) == []
        assert result["messages"][-1].content == "hey, what's up?"
