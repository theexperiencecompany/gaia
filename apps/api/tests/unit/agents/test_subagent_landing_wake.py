"""A background subagent's landing must reach an executor run, every time, as a fresh run.

Driven through the real busy lock, inbox and detached-run preparation on fakeredis;
only the stream/websocket edges and the task spawn itself are doubled.
"""

from collections.abc import AsyncIterator, Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis.aioredis
import pytest

from app.agents.core.background import (
    executor_runner as er,
)
from app.agents.core.background.executor_channel import ExecutorInbox
from app.agents.core.background.executor_queue import release_lock_if_owned
from app.agents.core.background.run_stop import request_stop
from app.agents.core.background.running_registry import RunningSubagents
from app.agents.core.subagents import delegation as landing
from app.agents.core.subagents.delegation import Delegation, SubagentDisplay
from app.agents.core.subagents.subagent_runner import SubagentExecutionContext
from app.agents.prompts.delegation_prompts import SUBAGENT_CUT_BY_RESTART
from app.constants.agents import AgentTag
from app.db.redis import redis_cache
from app.models.agent_models import AgentConfigurable, RunningSubagent
from app.models.user_models import AuthenticatedUser
from tests.unit.services.conversation.runtime_doubles import Runtime

pytestmark = [
    pytest.mark.unit,
    pytest.mark.usefixtures("stored_conversation_source", "stored_conversation_app"),
]

CONVERSATION = "conv-1"

#: A subagent's own configurable, as the landing code holds it: its thread, its
#: row id, and the turn-scoped hints of the turn that dispatched it.
SUBAGENT_CONFIGURABLE: AgentConfigurable = {
    "user_id": "u1",
    "email": "u1@example.com",
    "user_name": "Ada",
    "user_timezone": "Europe/London",
    "conversation_id": CONVERSATION,
    "thread_id": f"spawn_{CONVERSATION}_call-1",
    "subagent_id": "row-1",
    "tool_category": "gmail",
    "selected_tool": "GMAIL_SEND_EMAIL",
    "execution_mode": "interactive",
}


@pytest.fixture
async def spawned(conversation_runtime: Runtime) -> AsyncIterator[AsyncMock]:
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with (
        patch.object(redis_cache, "redis", client),
        patch.object(er, "record_work_carried", AsyncMock(return_value=True)),
        patch.object(er, "_spawn_detached_run") as spawn,
    ):
        yield spawn
    await client.aclose()


def _delegation() -> Delegation:
    """Build a delegation whose own AND parent configurables carry every leakable key."""
    return Delegation(
        ctx=SubagentExecutionContext(
            subagent_graph=MagicMock(),
            agent_name="spawned_subagent",
            config={
                "agent_name": "spawned_subagent",
                "configurable": dict(SUBAGENT_CONFIGURABLE),
            },
            configurable=SUBAGENT_CONFIGURABLE.copy(),
            integration_id="spawn",
            initial_state={},
            user_id="u1",
        ),
        subagent_id="row-1",
        call_key="call-1",
        task="summarize",
        display=SubagentDisplay(name="summarize", agent_type="spawned"),
        parent_configurable=SUBAGENT_CONFIGURABLE.copy(),
    )


async def _land(result: str) -> None:
    await landing._land(_delegation(), result)


async def _finish_run(spawn: AsyncMock) -> None:
    """Finish the collection run the last landing started, freeing the conversation."""
    run = spawn.call_args.args[0].run
    await release_lock_if_owned(CONVERSATION, run.stream_id, run.task_id)


class TestEveryLandingIsCollected:
    async def test_a_second_landing_after_the_collection_run_finished_starts_another(
        self, spawned: AsyncMock
    ) -> None:
        await _land("first result")
        await _finish_run(spawned)
        await _land("second result")

        assert spawned.call_count == 2

    async def test_landings_while_the_collection_run_is_live_start_nothing_more(
        self, spawned: AsyncMock
    ) -> None:
        await _land("first result")
        await _land("second result")

        assert spawned.call_count == 1


class TestARunWhoseServerDied:
    """A crash told the user their work stopped, while the executor waited for a result nobody sends."""

    RUN = RunningSubagent(
        subagent_id="row-1",
        subagent_thread_id="spawn-thread",
        integration_id="spawn",
        agent_name="spawned_subagent",
        task_summary="summarize",
        started_at="",
        stream_id="subagent_s1",
        dispatched_by="s0",
    )

    @pytest.fixture
    def closed(self) -> Iterator[AsyncMock]:
        async def owner(user_id: str) -> AuthenticatedUser:
            return AuthenticatedUser(user_id=user_id)

        with (
            patch.object(landing, "require_owner", owner),
            patch.object(landing, "close_folded_stream", new_callable=AsyncMock) as close,
        ):
            yield close

    async def test_its_executor_learns_it_was_cut_off_once(
        self, spawned: AsyncMock, closed: AsyncMock
    ) -> None:
        assert await RunningSubagents(CONVERSATION).claim(self.RUN)

        assert await landing.land_lost_run(CONVERSATION, "u1", "subagent_s1")
        assert not await landing.land_lost_run(CONVERSATION, "u1", "subagent_s1")

        assert spawned.call_args.args[0].configurable["user_id"] == "u1"
        (entry,) = await ExecutorInbox(CONVERSATION).read()
        assert (entry.tag, entry.text) == (
            AgentTag.SUBAGENT_RESULT,
            "summarize (subagent row-1): Error from summarize: " + SUBAGENT_CUT_BY_RESTART,
        )
        closed.assert_awaited_once_with("subagent_s1", conversation_id=CONVERSATION, user_id="u1")
        # Its thread is free for the executor to run the rest on.
        assert await RunningSubagents(CONVERSATION).claim(self.RUN)

    @pytest.mark.parametrize("stopped", [False, True])
    async def test_its_browsers_close_only_when_the_user_had_stopped_it(
        self,
        monkeypatch: pytest.MonkeyPatch,
        spawned: AsyncMock,
        closed: AsyncMock,
        stopped: bool,
    ) -> None:
        after = AsyncMock()
        monkeypatch.setattr(landing, "after_subagent", after)
        await RunningSubagents(CONVERSATION).claim(self.RUN)
        if stopped:
            await request_stop("subagent_s1")

        assert await landing.land_lost_run(CONVERSATION, "u1", "subagent_s1")

        after.assert_awaited_once_with(CONVERSATION, "u1", "subagent_s1", stopped=stopped)

    async def test_one_the_user_had_stopped_starts_nothing(
        self, spawned: AsyncMock, closed: AsyncMock
    ) -> None:
        await RunningSubagents(CONVERSATION).claim(self.RUN)
        await request_stop("subagent_s1")

        assert await landing.land_lost_run(CONVERSATION, "u1", "subagent_s1")

        spawned.assert_not_called()
        closed.assert_awaited_once()

    async def test_other_work_is_not_taken_for_it(
        self, spawned: AsyncMock, closed: AsyncMock
    ) -> None:
        await RunningSubagents(CONVERSATION).claim(self.RUN)

        assert not await landing.land_lost_run(CONVERSATION, "u1", "task-1")

        spawned.assert_not_called()
        closed.assert_not_awaited()


class TestTheCollectionRunIsFresh:
    async def test_it_carries_the_user_but_nothing_of_the_subagents_run(
        self, spawned: AsyncMock
    ) -> None:
        await _land("result")

        configurable = spawned.call_args.args[0].configurable
        assert configurable["user_id"] == "u1"
        assert configurable["user_timezone"] == "Europe/London"
        assert configurable["thread_id"] == CONVERSATION
        for leaked in ("subagent_id", "tool_category", "selected_tool"):
            assert leaked not in configurable
