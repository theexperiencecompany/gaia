"""A run in a temporary chat: what of the user it is given, and that nothing of it is learned or traced."""

from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import HumanMessage
import pytest

from app.agents.context.assemble import _sections_of
from app.agents.context.section_context import SectionContext
from app.agents.context.sections import SectionId
from app.agents.context.slots import PromptSlot
from app.agents.context.tiers import AgentTier
from app.agents.core.nodes.memory_node import memory_node
from app.agents.tools import memory_tools
from app.constants.chat import TemporaryChat
from app.helpers import agent_helpers
from app.helpers.agent_helpers import AgentIdentity, AgentThread, AgentTurn, build_agent_config
from app.models.agent_config import AgentConfigurable
from app.models.agent_models import agent_user_context
from app.override.langgraph_bigtool.utils import State
from tests.factories import make_authenticated_user

USER = "65f1a2b3c4d5e6f708192a3b"
REMEMBERED = {
    SectionId.USER_PREFS,
    SectionId.NEW_USER_GUIDANCE,
    SectionId.CORE_MEMORY,
    SectionId.AGENDA_ACTIVITY,
    SectionId.FAST_MEMORY_RECALL,
    SectionId.MEMORY_RECALL,
    SectionId.SAID_BEFORE,
    SectionId.TRACKED_TODOS,
    SectionId.RUNNING_ELSEWHERE,
}


def _sections(tier: AgentTier, temporary: TemporaryChat | None) -> set[SectionId]:
    ctx = SectionContext(tier=tier, temporary=temporary)
    return {
        section.id
        for slot in (PromptSlot.DYNAMIC_STABLE, PromptSlot.MEMORY_RECALL)
        for section in _sections_of(ctx, slot)
    }


@pytest.mark.parametrize("tier", [AgentTier.COMMS, AgentTier.EXECUTOR])
def test_without_memory_no_section_tells_it_about_the_user_and_with_memory_all_do(
    tier: AgentTier,
) -> None:
    ordinary = _sections(tier, None)
    assert ordinary & REMEMBERED
    assert _sections(tier, TemporaryChat.WITH_MEMORY) == ordinary
    assert _sections(tier, TemporaryChat.WITHOUT_MEMORY) == ordinary - REMEMBERED


def test_a_queued_runs_plain_string_still_leaves_memory_out() -> None:
    stored = cast(AgentConfigurable, {"temporary": "without_memory"})
    ctx = SectionContext.from_configurable(AgentTier.EXECUTOR, stored)
    assert ctx.temporary is TemporaryChat.WITHOUT_MEMORY


async def _config(temporary: TemporaryChat | None, parent: AgentConfigurable | None = None):
    with patch.object(agent_helpers, "read_presence", AsyncMock(return_value=None)):
        return await build_agent_config(
            identity=AgentIdentity(
                conversation_id="c1",
                user=agent_user_context(make_authenticated_user(user_id=USER)),
                agent_name="comms_agent",
            ),
            thread=AgentThread(base_configurable=parent),
            turn=AgentTurn(temporary=temporary),
        )


async def test_neither_it_nor_a_run_under_it_is_traced() -> None:
    handler = MagicMock()
    with patch.object(agent_helpers, "build_langfuse_callback", return_value=handler) as build:
        root = await _config(TemporaryChat.WITH_MEMORY)
        child = await _config(None, root["configurable"])
        build.assert_not_called()
        assert child["configurable"]["temporary"] == TemporaryChat.WITH_MEMORY
        assert handler in (await _config(None))["callbacks"]


@pytest.mark.parametrize("kind", list(TemporaryChat))
async def test_nothing_said_in_it_is_learned(kind: TemporaryChat) -> None:
    said = cast(State, {"messages": [HumanMessage(content="I moved to Lisbon last week", id="m1")]})
    run = {"user_id": USER, "conversation_id": "c1", "thread_id": "c1"}
    # The spawn is given a coroutine nobody awaits here.
    with patch(
        "app.agents.core.nodes.memory_node.spawn_background_task",
        side_effect=lambda coro, **_: coro.close(),
    ) as spawn:
        await memory_node(said, {"configurable": {**run, "temporary": kind}}, MagicMock())
        spawn.assert_not_called()
        spawn.side_effect = lambda coro, **_: (coro.close(), MagicMock())[1]
        await memory_node(said, {"configurable": run}, MagicMock())
        assert spawn.called


SAVES = {
    "add_memory": {"content": "x"},
    "update_memory": {"memory_id": "x", "new_content": "x"},
    "update_memory_document": {"doc_type": "user", "content": "x"},
}
READS = {
    "search_memory": {"query": "x"},
    "forget_memory": {"about": "x"},
    "search_journal": {"query": "x"},
    "search_conversations": {"query": "x", "messages": []},
    "get_journal": {},
    "read_memory_document": {"doc_type": "user"},
}


def test_every_memory_tool_is_one_or_the_other() -> None:
    assert {tool.name for tool in memory_tools.tools} == {*SAVES, *READS}


@pytest.mark.parametrize("tool", memory_tools.tools, ids=lambda tool: tool.name)
async def test_a_memory_tool_saves_nothing_and_reads_only_when_allowed(tool) -> None:
    args = {**SAVES, **READS}[tool.name]

    async def call(kind: TemporaryChat) -> tuple[bool, str]:
        engine = MagicMock()
        for name in (n for n in dir(memory_tools.memory_engine) if not n.startswith("_")):
            setattr(engine, name, AsyncMock(side_effect=RuntimeError("reached memory")))
        config = {"configurable": {"user_id": USER, "temporary": kind}}
        with (
            patch.object(memory_tools, "memory_engine", engine),
            patch.object(
                memory_tools, "local_today", AsyncMock(side_effect=RuntimeError("reached memory"))
            ),
        ):
            try:
                answer = await tool.coroutine(config=config, **args)
            except RuntimeError:
                return True, ""
        return "reached memory" in answer, answer

    reached, answer = await call(TemporaryChat.WITHOUT_MEMORY)
    assert not reached
    assert "temporary chat" in answer
    reached, _ = await call(TemporaryChat.WITH_MEMORY)
    assert reached is (tool.name in READS)
