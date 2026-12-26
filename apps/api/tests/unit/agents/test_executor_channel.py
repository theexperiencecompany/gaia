"""The live channel by which work reaches a running executor.

Redis is real (fakeredis) so the inbox's list mechanics run for real; the drain
rule is tested as a pure function because that is what it is.

The load-bearing assertion in this file is that a drained entry is STAGED for the
model node to commit, not merely appended to the hook's returned state. A
pre-model hook's return shapes one LLM call and is then discarded, so a channel
built on the append alone would show the user's message to the executor exactly
once and then lose it — silently, and only in production.
"""

import asyncio
from collections.abc import AsyncIterator, Iterator
from typing import cast
from unittest.mock import ANY, AsyncMock, patch

import fakeredis.aioredis
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.store.memory import InMemoryStore
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.agents.core.background import executor_channel as channel
from app.agents.core.background.executor_channel import (
    ExecutorInbox,
    as_interjection,
    continues_unread,
    decide_drain,
    drain_inbox_hook,
)
from app.constants.agents import AgentTag
from app.constants.executor import INBOX_ENTRY_ID
from app.constants.llm import PRO_PER_REQUEST_TOKEN_CEILING
from app.constants.log_tags import LogTag
from app.db.redis import AsyncRedisCommands, redis_cache
from app.models.agent_models import InboxEntry
from app.models.llm_call_models import ModelCallSpend
from app.override.langgraph_bigtool.utils import (
    INJECTED_MESSAGES_KEY,
    State,
    pop_injected_messages,
)
from app.services.cost_budget import get_request_tokens, record_model_call_usage
from tests.helpers import at, captured_wide_event

CONVERSATION = "conv-1"
FIRST_TURN_REQUEST = "root-req-first-turn"
#: A real executor run carries the WRAPPED thread id and the conversation id
#: separately. Keying the drain on thread_id silently misses the inbox.
CONFIG: RunnableConfig = {
    "configurable": {
        "thread_id": f"executor_{CONVERSATION}",
        "conversation_id": CONVERSATION,
    }
}
#: The same run as CONFIG, carrying the id of the user turn that started it.
RUN_CONFIG: RunnableConfig = {
    "configurable": {**CONFIG["configurable"], "root_request_id": FIRST_TURN_REQUEST}
}


def _state(*messages: AnyMessage) -> State:
    """Build a graph state holding just these messages, the only key the drain reads."""
    return {"messages": list(messages)}


#: Pre-model hooks never read the store; the hook chain still hands one over.
STORE = InMemoryStore()


@pytest.fixture
async def redis() -> AsyncIterator[AsyncRedisCommands]:
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with patch.object(channel, "redis_cache") as cache:
        cache.client = client
        # Typed as the app types its own client: redis-py's shared stubs make every await ambiguous.
        yield cast(AsyncRedisCommands, client)
    await client.aclose()


@pytest.fixture
def inbox(redis: AsyncRedisCommands) -> ExecutorInbox:
    return ExecutorInbox(CONVERSATION)


class TestInbox:
    async def test_append_then_read_round_trips(self, inbox: ExecutorInbox) -> None:
        await inbox.append("t1", "also check spam")

        assert await inbox.read() == [
            InboxEntry(id="t1", text="also check spam", tag=AgentTag.USER_INTERJECTION)
        ]

    async def test_a_decision_entry_keeps_the_work_it_continues_and_retires_exactly(
        self, inbox: ExecutorInbox
    ) -> None:
        entry = await inbox.append("t1", "APPROVAL_READY ap1", continues="w1")

        assert [stored.continues for stored in await inbox.read()] == ["w1"]
        await inbox.retire(entry)
        assert await inbox.read() == []

    async def test_read_is_not_destructive(self, inbox: ExecutorInbox) -> None:
        """A run may die between reading and committing; a read that consumed would lose the user's message with nothing left to recover it from."""
        await inbox.append("t1", "also check spam")

        await inbox.read()

        assert await inbox.count() == 1

    async def test_entries_come_back_oldest_first(self, inbox: ExecutorInbox) -> None:
        await inbox.append("t1", "first")
        await inbox.append("t2", "second")

        assert [entry.text for entry in await inbox.read()] == ["first", "second"]

    async def test_retire_removes_only_the_named_entry(self, inbox: ExecutorInbox) -> None:
        first = await inbox.append("t1", "first")
        await inbox.append("t2", "second")

        await inbox.retire(first)

        assert [entry.id for entry in await inbox.read()] == ["t2"]

    async def test_discard_removes_only_the_named_ids(self, inbox: ExecutorInbox) -> None:
        await inbox.append("t1", "first")
        await inbox.append("t2", "second")

        removed = await inbox.discard({"t2"})

        assert removed == ["t2"]
        assert [entry.id for entry in await inbox.read()] == ["t1"]

    async def test_clear_does_not_drop_a_concurrent_append(
        self, inbox: ExecutorInbox, redis
    ) -> None:
        """BUG: cancelling a run counted then deleted the inbox in two steps, so a steering append that landed in between was counted and swept away."""
        await inbox.append("pending", "the task being cancelled")

        entered = asyncio.Event()
        proceed = asyncio.Event()
        real_pipeline = redis.pipeline

        def gated_pipeline(*args, **kwargs):
            pipe = real_pipeline(*args, **kwargs)
            real_execute = pipe.execute

            async def execute(*a, **k):
                entered.set()  # clear() has detached and is about to delete
                await proceed.wait()
                return await real_execute(*a, **k)

            pipe.execute = execute
            return pipe

        with patch.object(redis, "pipeline", gated_pipeline):
            clearing = asyncio.create_task(inbox.clear())
            await entered.wait()
            await inbox.append("steer", "work on billing instead")
            proceed.set()
            removed = await clearing

        assert removed == 1
        assert [entry.id for entry in await inbox.read()] == ["steer"]

    async def test_clear_drops_the_work_and_keeps_the_stop_notices(
        self, inbox: ExecutorInbox
    ) -> None:
        """A second Stop must not report the first one's notices as pending work, or wipe them."""
        await inbox.append("pending", "the task being cancelled")
        await inbox.announce_interruption()

        removed = await inbox.clear()

        assert removed == 1
        assert [entry.tag for entry in await inbox.read()] == [AgentTag.EXECUTOR_INTERRUPTED]
        assert await inbox.clear() == 0

    async def test_an_unreadable_entry_does_not_wedge_the_channel(
        self, inbox: ExecutorInbox, redis
    ) -> None:
        """One corrupt value must not strand every later message behind it."""
        await redis.rpush(f"executor:inbox:{CONVERSATION}", b"{not json")
        await inbox.append("t1", "also check spam")

        assert [entry.id for entry in await inbox.read()] == ["t1"]

    async def test_interruption_carries_the_redirect_as_its_own_entry(
        self, inbox: ExecutorInbox
    ) -> None:
        """BUG: the redirect used to be folded into the notice text, so the two were indistinguishable — and finalize, seeing pending work, started a fresh run for a BARE stop whose task was the stop notice itself."""
        await inbox.announce_interruption("search my calendar instead")

        notice, redirect = await inbox.read()
        assert notice.tag is AgentTag.EXECUTOR_INTERRUPTED
        assert "INTERRUPTED" in notice.text
        assert "search my calendar instead" not in notice.text
        assert redirect.tag is AgentTag.USER_INTERJECTION
        assert redirect.text == "search my calendar instead"

    async def test_interruption_without_a_redirect_is_a_notice_alone(
        self, inbox: ExecutorInbox
    ) -> None:
        await inbox.announce_interruption(None)

        (entry,) = await inbox.read()
        assert entry.tag is AgentTag.EXECUTOR_INTERRUPTED
        assert "Do not" in entry.text or "do not" in entry.text

    async def test_every_pending_entry_is_read_not_just_the_first_few(
        self, inbox: ExecutorInbox
    ) -> None:
        for n in range(4):
            await inbox.append(f"t{n}", f"message {n}")

        assert [entry.id for entry in await inbox.read()] == ["t0", "t1", "t2", "t3"]

    async def test_an_entry_is_stored_as_canonical_json(
        self, inbox: ExecutorInbox, redis: AsyncRedisCommands
    ) -> None:
        """Retire removes by exact value, so the stored bytes must not depend on how the dict was built."""
        await inbox.append("t1", "also check spam")

        assert await redis.lrange(f"executor:inbox:{CONVERSATION}", 0, -1) == [
            '{"id": "t1", "tag": "user_interjection", "text": "also check spam"}'
        ]

    async def test_retire_drops_one_copy_of_a_duplicated_entry(self, inbox: ExecutorInbox) -> None:
        entry = await inbox.append("t1", "also check spam")
        await inbox.append("t1", "also check spam")

        await inbox.retire(entry)

        assert await inbox.read() == [entry]

    async def test_an_entry_written_before_tags_existed_reads_as_the_user(
        self, inbox: ExecutorInbox, redis: AsyncRedisCommands
    ) -> None:
        await redis.rpush(f"executor:inbox:{CONVERSATION}", '{"id": "t0", "text": "legacy"}')

        assert await inbox.read() == [
            InboxEntry(id="t0", text="legacy", tag=AgentTag.USER_INTERJECTION)
        ]

    async def test_an_unreadable_entry_is_logged_when_dropped(
        self, inbox: ExecutorInbox, redis: AsyncRedisCommands
    ) -> None:
        await redis.rpush(f"executor:inbox:{CONVERSATION}", "{not json")

        async with captured_wide_event() as event:
            assert await inbox.read() == []

        assert event["warnings"] == [
            {
                "msg": f"{LogTag.AGENT} Discarding unreadable executor inbox entry",
                "error_type": "JSONDecodeError",
                "error": ANY,
            }
        ]

    async def test_a_second_interruption_is_not_mistaken_for_the_first(
        self, inbox: ExecutorInbox
    ) -> None:
        """Each announcement mints fresh ids; a reused id would retire the new pair as already delivered."""
        await inbox.announce_interruption("search my calendar instead")
        first = await inbox.read()
        await inbox.announce_interruption("then check my email")

        result = await drain_inbox_hook(
            _state(*(as_interjection(entry) for entry in first)), CONFIG, STORE
        )

        injected = at(result, INJECTED_MESSAGES_KEY)
        assert len(injected) == 2
        assert "then check my email" in injected[1].content


class TestWithoutRedis:
    """With no Redis client the channel reads as empty, never as holding phantom work."""

    @pytest.fixture(autouse=True)
    def no_client(self) -> Iterator[None]:
        with patch.object(channel, "redis_cache") as cache:
            cache.client = None
            yield

    async def test_nothing_is_pending(self) -> None:
        inbox = ExecutorInbox(CONVERSATION)

        assert await inbox.count() == 0
        assert await inbox.read() == []

    async def test_clearing_reports_nothing_removed(self) -> None:
        assert await ExecutorInbox(CONVERSATION).clear() == 0


class TestDecideDrain:
    """The rule itself: what gets injected, and what gets dropped."""

    def test_an_unseen_entry_is_injected(self) -> None:
        entry = InboxEntry(id="t1", text="also check spam")

        drain = decide_drain([entry], [HumanMessage(content="find my flight email")])

        assert drain.inject == [entry]
        assert drain.retire == []

    def test_an_entry_already_in_the_thread_is_retired_not_reinjected(self) -> None:
        entry = InboxEntry(id="t1", text="also check spam")
        committed = HumanMessage(content="x", additional_kwargs={INBOX_ENTRY_ID: "t1"})

        drain = decide_drain([entry], [committed])

        assert drain.inject == []
        assert drain.retire == [entry]

    def test_an_entry_is_retired_only_once_actually_committed(self) -> None:
        """Retiring on read would lose the message if the run then died."""
        entry = InboxEntry(id="t1", text="also check spam")

        drain = decide_drain([entry], [AIMessage(content="still working")])

        assert drain.retire == []

    def test_a_mixed_inbox_splits(self) -> None:
        seen = InboxEntry(id="t1", text="old")
        fresh = InboxEntry(id="t2", text="new")
        committed = HumanMessage(content="x", additional_kwargs={INBOX_ENTRY_ID: "t1"})

        drain = decide_drain([seen, fresh], [committed])

        assert drain.inject == [fresh]
        assert drain.retire == [seen]


class TestContinuesUnread:
    def test_a_decision_for_the_work_the_thread_never_received_is_unread(self) -> None:
        decision = InboxEntry(id="d1", text="APPROVAL_READY ap1", continues="w1")

        assert continues_unread([decision], [AIMessage(content="working")], "w1") is True

    def test_a_decision_already_in_the_thread_is_read(self) -> None:
        decision = InboxEntry(id="d1", text="APPROVAL_READY ap1", continues="w1")
        committed = HumanMessage(content="x", additional_kwargs={INBOX_ENTRY_ID: "d1"})

        assert continues_unread([decision], [committed], "w1") is False

    def test_a_decision_for_other_work_does_not_count(self) -> None:
        """Approving an older card while another task runs must not silence that task."""
        decision = InboxEntry(id="d1", text="APPROVAL_READY ap1", continues="w-old")

        assert continues_unread([decision], [], "w1") is False

    def test_other_unread_work_does_not_count(self) -> None:
        assert continues_unread([InboxEntry(id="t1", text="also check spam")], [], "w1") is False


class TestFraming:
    def test_an_interjection_reads_as_the_user_speaking(self) -> None:
        message = as_interjection(InboxEntry(id="t1", text="also check spam"))

        assert isinstance(message, HumanMessage)
        assert "<user_interjection>" in message.content
        assert message.additional_kwargs[INBOX_ENTRY_ID] == "t1"

    def test_an_interruption_uses_its_own_tag(self) -> None:
        entry = InboxEntry(id="t1", text="stopped", tag=AgentTag.EXECUTOR_INTERRUPTED)

        assert "<executor_interrupted>" in as_interjection(entry).content


class TestDrainHook:
    async def test_pending_work_is_injected_into_the_model_input(
        self, inbox: ExecutorInbox
    ) -> None:
        await inbox.append("t1", "also check spam")
        state = _state(HumanMessage(content="find my flight email"))

        result = await drain_inbox_hook(state, CONFIG, STORE)

        assert "also check spam" in result["messages"][-1].content

    async def test_pending_work_is_staged_for_the_model_node_to_commit(
        self, inbox: ExecutorInbox
    ) -> None:
        """Without the staging the message reaches ONE model call and is then gone from the thread — the whole bug this channel exists to avoid."""
        await inbox.append("t1", "also check spam")

        result = await drain_inbox_hook(_state(), CONFIG, STORE)

        staged = pop_injected_messages(result)
        assert [m.additional_kwargs[INBOX_ENTRY_ID] for m in staged] == ["t1"]

    async def test_an_already_committed_entry_is_not_injected_twice(
        self, inbox: ExecutorInbox
    ) -> None:
        await inbox.append("t1", "also check spam")
        committed = HumanMessage(content="x", additional_kwargs={INBOX_ENTRY_ID: "t1"})

        result = await drain_inbox_hook(_state(committed), CONFIG, STORE)

        assert result.get(INJECTED_MESSAGES_KEY, []) == []

    @pytest.mark.regression
    async def test_a_winding_down_call_leaves_pending_work_for_the_next_run(
        self, inbox: ExecutorInbox
    ) -> None:
        """Regression: an approval's change landed in the tool-less report call and was never acted on."""
        await inbox.append("t1", "APPROVAL_READY a1: make the call again with the change")
        winding: RunnableConfig = {"configurable": {**CONFIG["configurable"], "winding_down": True}}

        result = await drain_inbox_hook(_state(), winding, STORE)

        assert result.get(INJECTED_MESSAGES_KEY, []) == []
        assert [entry.id for entry in await inbox.read()] == ["t1"]

    async def test_injecting_does_not_remove_the_entry(self, inbox: ExecutorInbox) -> None:
        """Staging is not committing: a run that dies at the model call must leave the entry pending, so the thread stays the only record of what was actually delivered."""
        await inbox.append("t1", "also check spam")

        await drain_inbox_hook(_state(), CONFIG, STORE)

        assert [entry.id for entry in await inbox.read()] == ["t1"]

    async def test_a_committed_entry_is_retired_from_redis(self, inbox: ExecutorInbox) -> None:
        await inbox.append("t1", "also check spam")
        committed = HumanMessage(content="x", additional_kwargs={INBOX_ENTRY_ID: "t1"})

        await drain_inbox_hook(_state(committed), CONFIG, STORE)

        assert await inbox.count() == 0

    async def test_an_empty_inbox_leaves_the_turn_untouched(self, inbox: ExecutorInbox) -> None:
        state = _state(AIMessage(content="working"))

        assert await drain_inbox_hook(state, CONFIG, STORE) is state

    async def test_a_turn_with_no_conversation_is_left_alone(self, inbox: ExecutorInbox) -> None:
        await inbox.append("t1", "also check spam")
        state = _state()

        async with captured_wide_event() as event:
            assert await drain_inbox_hook(state, {"configurable": {}}, STORE) is state

        assert event["warnings"] == [
            {"msg": f"{LogTag.AGENT} drain_inbox_hook: run carries no conversation_id"}
        ]

    async def test_the_wrapped_thread_id_is_not_mistaken_for_the_conversation(
        self, inbox: ExecutorInbox
    ) -> None:
        """The executor runs on executor_<conversation>."""
        await inbox.append("t1", "also check spam")
        thread_only: RunnableConfig = {"configurable": {"thread_id": f"executor_{CONVERSATION}"}}

        assert await drain_inbox_hook(_state(), thread_only, STORE) == {"messages": []}

    async def test_a_redis_failure_never_breaks_the_turn(self, inbox: ExecutorInbox) -> None:
        """Reading the inbox is enrichment; failing it must not fail the run."""
        state = _state(HumanMessage(content="find my flight email"))
        async with captured_wide_event() as event:
            with patch.object(ExecutorInbox, "read", side_effect=RuntimeError("redis down")):
                assert await drain_inbox_hook(state, CONFIG, STORE) is state

        assert event["errors"] == [
            {"msg": f"{LogTag.AGENT} drain_inbox_hook failed", "error_type": "RuntimeError"}
        ]

    async def test_a_state_with_no_messages_yet_still_receives_pending_work(
        self, inbox: ExecutorInbox
    ) -> None:
        await inbox.append("t1", "also check spam")

        result = await drain_inbox_hook(cast(State, {}), CONFIG, STORE)

        assert [m.additional_kwargs[INBOX_ENTRY_ID] for m in result["messages"]] == ["t1"]

    async def test_the_injected_count_lands_on_the_wide_event(self, inbox: ExecutorInbox) -> None:
        await inbox.append("t1", "first thing")
        await inbox.append("t2", "second thing")

        async with captured_wide_event() as event:
            await drain_inbox_hook(_state(), CONFIG, STORE)

        assert event["executor_inbox_injected"] == 2

    async def test_entries_are_injected_in_the_order_they_arrived(
        self, inbox: ExecutorInbox
    ) -> None:
        await inbox.append("t1", "first thing")
        await inbox.append("t2", "second thing")

        result = await drain_inbox_hook(_state(), CONFIG, STORE)

        injected = [m.content for m in at(result, INJECTED_MESSAGES_KEY)]
        assert "first thing" in injected[0]
        assert "second thing" in injected[1]


class TestAnAbsorbedUserTurnGetsItsOwnRequestCeiling:
    """A user message absorbed by a busy run is charged to a ceiling of its own.

    A busy executor run takes later user messages in through this inbox instead of
    starting a run per message. The request ceiling counts tokens per root_request_id,
    and the run keeps the id of the turn that started it, so before this every
    message the user sent while it worked was charged against that first turn's
    ceiling: a long conversation stopped on "This request hit its safety ceiling"
    while each turn on its own was well under it.
    """

    @pytest.fixture(autouse=True)
    def budget_redis(self, redis: AsyncRedisCommands) -> Iterator[None]:
        with patch.object(redis_cache, "redis", redis):
            yield

    async def _first_turn_spent(self, tokens: int) -> None:
        await record_model_call_usage(
            None,
            ModelCallSpend(input_tokens=tokens),
            FIRST_TURN_REQUEST,
            charge_to_budget=False,
        )

    @pytest.mark.regression
    async def test_a_new_user_message_restarts_the_ceiling(self, inbox: ExecutorInbox) -> None:
        await self._first_turn_spent(PRO_PER_REQUEST_TOKEN_CEILING)
        await inbox.append("t2", "now do the same for my work account")

        async with captured_wide_event() as event:
            await drain_inbox_hook(_state(), RUN_CONFIG, STORE)

        assert await get_request_tokens(FIRST_TURN_REQUEST) == 0
        assert event["request_ceiling_restarted"] is True

    async def test_a_decision_on_an_approval_restarts_the_ceiling(
        self, inbox: ExecutorInbox
    ) -> None:
        """A no that asks for something else is new work, and would have had a run of its own when idle."""
        await self._first_turn_spent(PRO_PER_REQUEST_TOKEN_CEILING)
        await inbox.append("d1", "DECISION ap_1=DENIED", AgentTag.HIL_DECISION)

        await drain_inbox_hook(_state(), RUN_CONFIG, STORE)

        assert await get_request_tokens(FIRST_TURN_REQUEST) == 0

    async def test_a_subagent_result_does_not_restart_it(self, inbox: ExecutorInbox) -> None:
        """Work the run started reporting back is the same turn, not a new one."""
        await self._first_turn_spent(1_000)
        await inbox.append("r1", "found 3 invoices", AgentTag.SUBAGENT_RESULT)

        async with captured_wide_event() as event:
            await drain_inbox_hook(_state(), RUN_CONFIG, STORE)

        assert await get_request_tokens(FIRST_TURN_REQUEST) == 1_000
        assert "request_ceiling_restarted" not in event

    async def test_a_failed_restart_keeps_the_message_for_the_next_step(
        self, inbox: ExecutorInbox, redis: AsyncRedisCommands
    ) -> None:
        """The entry stays in the inbox, so the next model call injects it and restarts again."""
        await self._first_turn_spent(1_000)
        await inbox.append("t2", "now do the same for my work account")

        with patch.object(redis, "delete", AsyncMock(side_effect=RedisConnectionError("gone"))):
            assert await drain_inbox_hook(_state(), RUN_CONFIG, STORE) == _state()
        retried = await drain_inbox_hook(_state(), RUN_CONFIG, STORE)

        assert [m.additional_kwargs[INBOX_ENTRY_ID] for m in retried["messages"]] == ["t2"]
        assert await get_request_tokens(FIRST_TURN_REQUEST) == 0

    async def test_a_message_already_in_the_thread_does_not_restart_it_again(
        self, inbox: ExecutorInbox
    ) -> None:
        """Every model call drains; only the call that takes the message in restarts the count."""
        await self._first_turn_spent(1_000)
        await inbox.append("t2", "now do the same for my work account")
        committed = HumanMessage(content="x", additional_kwargs={INBOX_ENTRY_ID: "t2"})

        await drain_inbox_hook(_state(committed), RUN_CONFIG, STORE)

        assert await get_request_tokens(FIRST_TURN_REQUEST) == 1_000
