"""The per-subagent mailbox — the executor steering ONE running subagent.

Mirrors test_executor_channel one tier down. The point these prove that the
executor-inbox tests cannot: a steer the executor addressed to a specific
subagent thread reaches that subagent and NO sibling, and the inject/retire rule
is the shared one — so a subagent absorbs only what the executor sent it.
"""

from unittest.mock import patch

import fakeredis.aioredis
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.store.memory import InMemoryStore
import pytest

from app.agents.core.background import executor_channel as channel, subagent_channel as sub_channel
from app.agents.core.background.subagent_channel import (
    SubagentCancel,
    SubagentInbox,
    drain_subagent_inbox_hook,
)
from app.constants.agents import AgentTag
from app.constants.executor import INBOX_ENTRY_ID
from app.constants.log_tags import LogTag
from app.override.langgraph_bigtool.utils import State
from tests.helpers import captured_wide_event

pytestmark = pytest.mark.unit

THREAD_A = "gmail_executor_conv-1"
THREAD_B = "slack_executor_conv-1"


@pytest.fixture
async def redis():
    # SubagentInbox's list ops live in executor_channel (via RedisInbox);
    # SubagentCancel uses subagent_channel's own client — patch both to one fake.
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with (
        patch.object(channel, "redis_cache") as cache,
        patch.object(sub_channel, "redis_cache") as sub_cache,
    ):
        cache.client = client
        sub_cache.client = client
        yield client
    await client.aclose()


def _config(thread_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": thread_id, "conversation_id": "conv-1", "user_id": "u-1"}}


class TestSubagentInbox:
    async def test_append_defaults_to_the_subagent_interjection_tag(self, redis) -> None:
        inbox = SubagentInbox(THREAD_A)
        entry = await inbox.append("m1", "narrow to Q1 2024")
        assert entry.tag == AgentTag.SUBAGENT_INTERJECTION
        assert (await inbox.read())[0].text == "narrow to Q1 2024"


class TestDrainHook:
    async def test_a_steer_reaches_the_addressed_subagent(self, redis) -> None:
        await SubagentInbox(THREAD_A).append("m1", "narrow to Q1 2024")
        state = await drain_subagent_inbox_hook(
            {"messages": []}, _config(THREAD_A), store=InMemoryStore()
        )
        injected = "".join(str(m.content) for m in state["messages"])
        assert "narrow to Q1 2024" in injected
        assert f"<{AgentTag.SUBAGENT_INTERJECTION}>" in injected

    async def test_a_steer_never_reaches_a_sibling_subagent(self, redis) -> None:
        await SubagentInbox(THREAD_A).append("m1", "for gmail only")
        state = await drain_subagent_inbox_hook(
            {"messages": []}, _config(THREAD_B), store=InMemoryStore()
        )
        assert state["messages"] == []
        # still pending for its true addressee, untouched
        assert len(await SubagentInbox(THREAD_A).read()) == 1

    async def test_a_committed_steer_is_retired_not_reinjected(self, redis) -> None:
        inbox = SubagentInbox(THREAD_A)
        await inbox.append("m1", "narrow to Q1 2024")
        committed = HumanMessage(content="prior", additional_kwargs={INBOX_ENTRY_ID: "m1"})
        state = await drain_subagent_inbox_hook(
            {"messages": [committed]}, _config(THREAD_A), store=InMemoryStore()
        )
        assert state["messages"] == [committed]  # not injected a second time
        assert await inbox.read() == []  # dropped from the mailbox

    async def test_the_injection_is_counted_on_the_subagents_wide_event(self, redis) -> None:
        await SubagentInbox(THREAD_A).append("m1", "narrow to Q1 2024")

        async with captured_wide_event() as event:
            await drain_subagent_inbox_hook(
                {"messages": []}, _config(THREAD_A), store=InMemoryStore()
            )

        assert event["subagent_inbox_injected"] == 1

    async def test_a_run_with_no_thread_is_left_alone_and_says_so(self, redis) -> None:
        state: State = {"messages": [HumanMessage(content="hi")]}

        async with captured_wide_event() as event:
            drained = await drain_subagent_inbox_hook(
                state, {"configurable": {"conversation_id": "conv-1"}}, store=InMemoryStore()
            )

        assert drained is state
        assert [w["msg"] for w in event["warnings"]] == [
            f"{LogTag.AGENT} drain_subagent_inbox_hook: run carries no thread_id"
        ]

    async def test_an_unreadable_mailbox_never_breaks_the_turn(self, redis) -> None:
        state: State = {"messages": [HumanMessage(content="hi")]}

        with patch.object(redis, "lrange", side_effect=ConnectionError("redis down")):
            async with captured_wide_event() as event:
                drained = await drain_subagent_inbox_hook(
                    state, _config(THREAD_A), store=InMemoryStore()
                )

        assert drained is state
        (error,) = event["errors"]
        assert error["msg"] == f"{LogTag.AGENT} drain_subagent_inbox_hook failed"
        assert error["error_type"] == "ConnectionError"


class TestSubagentCancel:
    async def test_flag_round_trips(self, redis) -> None:
        cancel = SubagentCancel(THREAD_A)
        assert await cancel.is_requested() is False
        await cancel.request()
        assert await cancel.is_requested() is True
        await cancel.clear()
        assert await cancel.is_requested() is False

    async def test_cancel_is_isolated_per_subagent(self, redis) -> None:
        await SubagentCancel(THREAD_A).request()
        assert await SubagentCancel(THREAD_B).is_requested() is False
