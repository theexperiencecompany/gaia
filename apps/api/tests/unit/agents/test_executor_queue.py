"""Unit tests for the executor busy lock and detached-run materialization.

There is no queue any more: work handed to a busy executor goes to that
conversation's inbox (executor_channel) and the live run absorbs it. What
remains in executor_queue is the per-conversation busy lock and
prepare_run_from_item — the path a HIL resume rebuilds its run through.

Redis is real (fakeredis) here on purpose. The lock's whole job is atomic
ownership under SET NX with a TTL, and a mock that returns whatever the test
told it to proves nothing about that. It is also the only way to catch the
encoding bug this file pins: a lock written through the JSON-encoding wrapper
comes back quoted, so the run that wrote it reads its own lock as FOREIGN.
"""

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
import math
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

import fakeredis.aioredis
import pytest
import time_machine

from app.agents.core.background import executor_queue as eq, session as sess
from app.agents.core.background.executor_queue import (
    QUEUED_STREAM_ID_PREFIX,
    LockState,
    break_holder_lock,
    build_lock_value,
    build_run_item,
    get_lock_holder,
    get_lock_state,
    hold_run_alive,
    keep_alive,
    parse_lock_value,
    prepare_run_from_item,
    reclaim_dead_lock,
    release_lock_if_owned,
    safe_configurable,
    try_acquire_lock,
)
from app.agents.core.background.session import RunIdentity, RunKind, get_session
from app.constants.cache import (
    EXECUTOR_ALIVE_GIVE_UP_SECONDS,
    EXECUTOR_ALIVE_PREFIX,
    EXECUTOR_ALIVE_TTL,
    EXECUTOR_BUSY_PREFIX,
    EXECUTOR_BUSY_TTL,
    EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS,
)
from app.constants.llm import LLMProviderName
from app.constants.workflows import WorkflowDelivery
from app.db.redis import redis_cache
from app.models.agent_models import AgentConfigurable, ExecutorRunItem
from app.models.executor_activity_models import ExecutorActivity, ExecutorActivitySnapshot
from app.models.user_models import AuthenticatedUser
from app.utils import liveness
from shared.py.analytics import Dedupe
from shared.py.wide_events import log
from tests._harness.loop_clock import LoopClock
from tests._harness.waits import never, quiet
from tests.helpers import captured_wide_event

CONVERSATION = "conv-1"
BUSY_KEY = f"{EXECUTOR_BUSY_PREFIX}{CONVERSATION}"


@pytest.fixture(autouse=True)
def _clean_registry():
    sess._sessions.clear()
    yield
    sess._sessions.clear()


@pytest.fixture
async def redis() -> AsyncIterator[fakeredis.aioredis.FakeRedis]:
    """Provide the real redis_cache wrapper over a fake server, exactly as production reaches it — decode_responses=True included, since the lock is compared as a string."""
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with patch.object(redis_cache, "redis", client):
        yield client
    await client.aclose()


@pytest.fixture
def stream_side():
    """Record the session each detached run opens for its stream."""
    with patch.object(eq, "create_session", wraps=eq.create_session) as create_session:
        yield create_session


def _no_redis() -> Any:
    return patch.object(eq, "redis_cache", SimpleNamespace(client=None))


def _racing_pipeline(
    client: fakeredis.aioredis.FakeRedis, winner: str
) -> Callable[[], AbstractAsyncContextManager[Any]]:
    """Build a pipeline whose watched read is followed by another run writing the lock."""
    real_pipeline = client.pipeline

    @asynccontextmanager
    async def _pipeline() -> AsyncGenerator[Any]:
        async with real_pipeline() as pipe:
            read = pipe.get

            async def _read_then_lose_the_race(key: str) -> Any:
                seen = await read(key)
                await client.set(key, winner)
                return seen

            with patch.object(pipe, "get", new=_read_then_lose_the_race):
                yield pipe

    return _pipeline


def _identity(**overrides: Any) -> RunIdentity:
    fields: dict[str, Any] = {
        "stream_id": "",
        "conversation_id": CONVERSATION,
        "kind": RunKind.QUEUED,
        "task_id": "task-7",
        "user_message_id": "msg-1",
    }
    return RunIdentity(**{**fields, **overrides})


def _item(**overrides: Any) -> ExecutorRunItem:
    fields: dict[str, Any] = {
        "task": "summarize my inbox",
        "configurable": {
            "user_id": "u1",
            "email": "u1@x.com",
            "user_name": "Uno",
            # The stream the ORIGINAL turn ran on; it is dead by the time this
            # item is re-dispatched and must never be reused.
            "stream_id": "old-stream",
        },
        "identity": _identity(),
    }
    return build_run_item(**{**fields, **overrides})


class TestLockValue:
    def test_roundtrip(self) -> None:
        value = build_lock_value("stream-1", "task-1")
        assert parse_lock_value(value) == ("stream-1", "task-1")

    def test_missing_stream_id_builds_parseable_value(self) -> None:
        assert parse_lock_value(build_lock_value(None, "task-1")) == ("", "task-1")

    def test_parse_without_separator_returns_value_as_stream(self) -> None:
        assert parse_lock_value("legacy") == ("legacy", "")


class TestAcquireLock:
    """One executor per conversation — the acquisition is what enforces it."""

    async def test_acquire_is_exclusive_and_leaves_the_first_value_intact(self, redis) -> None:
        assert await try_acquire_lock(BUSY_KEY, build_lock_value("s1", "t1")) is True
        assert await try_acquire_lock(BUSY_KEY, build_lock_value("s2", "t2")) is False
        assert await redis.get(BUSY_KEY) == build_lock_value("s1", "t1")

    async def test_a_released_lock_can_be_acquired_again(self, redis) -> None:
        await try_acquire_lock(BUSY_KEY, build_lock_value("s1", "t1"))
        await release_lock_if_owned(CONVERSATION, "s1", "t1")

        assert await try_acquire_lock(BUSY_KEY, build_lock_value("s2", "t2")) is True

    async def test_the_lock_expires_so_a_dead_run_cannot_wedge_the_conversation(
        self, redis
    ) -> None:
        await try_acquire_lock(BUSY_KEY, build_lock_value("s1", "t1"))

        assert await redis.ttl(BUSY_KEY) == EXECUTOR_BUSY_TTL


class TestAContinuationTakesOverItsPausedRunsLock:
    """The paused run's kept lock passes to its continuation in one step, never through a free gap."""

    async def test_the_kept_lock_is_handed_to_the_continuation(self, redis, stream_side) -> None:
        kept = build_lock_value("queued_paused", "task-7")
        await redis.set(BUSY_KEY, kept)
        # Its holder still reads alive: only the handover, never a dead-lock reclaim, frees it.
        await hold_run_alive(CONVERSATION, kept)

        prepared = await prepare_run_from_item(
            CONVERSATION, _item(paused_stream_id="queued_paused")
        )

        assert prepared is not None
        assert await redis.get(BUSY_KEY) == build_lock_value(prepared.run.stream_id, "task-7")
        assert await redis.ttl(BUSY_KEY) == EXECUTOR_BUSY_TTL

    async def test_a_lock_another_run_took_is_never_handed_over(self, redis) -> None:
        held = build_lock_value("live-stream", "task-0")
        await redis.set(BUSY_KEY, held)

        handed = await eq._hand_over_lock(
            BUSY_KEY, build_lock_value("queued_paused", "task-7"), "continuation"
        )

        assert not handed
        assert await redis.get(BUSY_KEY) == held

    async def test_a_lock_taken_mid_handover_is_never_overwritten(self, redis) -> None:
        kept = build_lock_value("queued_paused", "task-7")
        await redis.set(BUSY_KEY, kept)
        real_pipeline = redis.pipeline

        def racing_pipeline(*args: Any, **kwargs: Any) -> Any:
            pipe = real_pipeline(*args, **kwargs)
            execute = pipe.execute

            async def execute_after_a_rival() -> Any:
                await redis.set(BUSY_KEY, "rival")
                return await execute()

            pipe.execute = execute_after_a_rival
            return pipe

        with patch.object(redis, "pipeline", racing_pipeline):
            handed = await eq._hand_over_lock(BUSY_KEY, kept, "continuation")

        assert not handed
        assert await redis.get(BUSY_KEY) == "rival"

    async def test_a_run_with_no_task_id_takes_over_its_kept_lock(self, redis, stream_side) -> None:
        kept = build_lock_value("queued_paused", "")
        await redis.set(BUSY_KEY, kept)
        await hold_run_alive(CONVERSATION, kept)

        prepared = await prepare_run_from_item(
            CONVERSATION,
            _item(identity=_identity(task_id=None), paused_stream_id="queued_paused"),
        )

        assert prepared is not None
        assert await redis.get(BUSY_KEY) == build_lock_value(prepared.run.stream_id, "")


class TestLockOwnership:
    """The ownership contract behind safe finalize handoffs.

    A stale run's finalize must not free (or extend) a lock a NEWER run now
    holds — that is what let two executors run in one conversation.
    """

    async def test_matching_value_is_ours(self, redis) -> None:
        await redis.set(BUSY_KEY, build_lock_value("s1", "t1"))
        assert await get_lock_state(CONVERSATION, "s1", "t1") is LockState.OURS

    async def test_missing_lock_is_free(self, redis) -> None:
        assert await get_lock_state(CONVERSATION, "s1", "t1") is LockState.FREE

    async def test_other_value_is_foreign(self, redis) -> None:
        await redis.set(BUSY_KEY, build_lock_value("other", "t9"))
        assert await get_lock_state(CONVERSATION, "s1", "t1") is LockState.FOREIGN

    async def test_a_run_without_a_task_id_still_owns_its_own_lock(self, redis) -> None:
        """A chat run carries no task_id, so its lock value is stream: with the task half EMPTY."""
        await redis.set(BUSY_KEY, "s1:")
        assert await get_lock_state(CONVERSATION, "s1", None) is LockState.OURS

    async def test_a_missing_task_id_does_not_match_a_lock_that_names_one(self, redis) -> None:
        await redis.set(BUSY_KEY, "s1:t1")
        assert await get_lock_state(CONVERSATION, "s1", None) is LockState.FOREIGN

    async def test_get_lock_holder_reports_the_stored_value(self, redis) -> None:
        await redis.set(BUSY_KEY, build_lock_value("s1", "t1"))
        assert await get_lock_holder(CONVERSATION) == "s1:t1"

    async def test_get_lock_holder_is_none_when_nobody_holds_it(self, redis) -> None:
        assert await get_lock_holder(CONVERSATION) is None

    async def test_release_deletes_only_when_owned(self, redis) -> None:
        await redis.set(BUSY_KEY, build_lock_value("s1", "t1"))

        await release_lock_if_owned(CONVERSATION, "s1", "t1")

        assert await redis.get(BUSY_KEY) is None

    async def test_release_never_deletes_a_foreign_lock(self, redis) -> None:
        await redis.set(BUSY_KEY, build_lock_value("other", "t9"))

        await release_lock_if_owned(CONVERSATION, "s1", "t1")

        assert await redis.get(BUSY_KEY) == build_lock_value("other", "t9")


class TestWithoutRedis:
    """How each answer degrades when Redis cannot be reached.

    These are not defaults, they are decisions: the lock may not block work it
    cannot verify, and nothing may promise a wake-up it cannot dedupe.
    """

    async def test_acquire_allows_execution(self) -> None:
        with _no_redis():
            assert await try_acquire_lock(BUSY_KEY, "s1:t1") is True

    async def test_lock_state_degrades_to_ours(self) -> None:
        with _no_redis():
            assert await get_lock_state(CONVERSATION, "s1", "t1") is LockState.OURS

    async def test_breaking_a_holders_lock_reports_it_is_not_gone(self) -> None:
        with _no_redis():
            assert await break_holder_lock(CONVERSATION, "s1:t1") is False

    async def test_preparing_a_run_yields_nothing(self, stream_side) -> None:
        with _no_redis():
            assert await prepare_run_from_item(CONVERSATION, _item()) is None
        stream_side.assert_not_called()


class TestBuildRunItem:
    """build_run_item is the single serialized shape a detached run is rebuilt from — fields must default so an ordinary item never accidentally carries resume-only identity."""

    def test_omits_bot_message_id_by_default(self) -> None:
        item = build_run_item(task="do it", configurable={"user_id": "u1"}, identity=_identity())
        assert item["bot_message_id"] is None

    def test_a_continuation_names_the_stream_whose_lock_it_takes_over(self) -> None:
        item = build_run_item(
            task="do it",
            configurable={"user_id": "u1"},
            identity=_identity(resumes=True),
            paused_stream_id="queued_s1",
        )
        assert item["paused_stream_id"] == "queued_s1"
        assert (
            build_run_item(task="do it", configurable={"user_id": "u1"}, identity=_identity())[
                "paused_stream_id"
            ]
            is None
        )

    def test_carries_bot_message_id_when_a_pause_supplies_it(self) -> None:
        item = build_run_item(
            task="do it",
            configurable={"user_id": "u1"},
            identity=_identity(bot_message_id="orig-msg-1"),
        )
        assert item["bot_message_id"] == "orig-msg-1"

    def test_the_stored_configurable_is_the_serializable_subset(self) -> None:
        item = build_run_item(
            task="do it",
            configurable=cast(
                AgentConfigurable,
                {
                    "user_id": "u1",
                    "workflow_id": "wf-1",
                    # Not declared on AgentConfigurable — LangGraph's own runtime
                    # keys look like this and must never reach a stored item.
                    "not_owned": "dropped",
                },
            ),
            identity=_identity(),
        )
        assert item["configurable"] == {"user_id": "u1", "workflow_id": "wf-1"}
        assert item["task_id"] == "task-7"
        assert item["user_message_id"] == "msg-1"
        assert item["conversation_id"] == CONVERSATION


class TestSafeConfigurable:
    """What survives a HIL resume.

    A dropped key does not make the re-dispatched run smaller — it makes it a
    *different* run than the one the user started, with no signal that it changed.
    """

    @pytest.mark.regression
    def test_carries_every_gaia_owned_key_including_non_scalars(self) -> None:
        configurable: AgentConfigurable = {
            "thread_id": "t",
            "conversation_id": "c",
            "user_id": "u",
            # THE model selection. Dropping it made a re-dispatched run resolve a
            # fresh lane instead of continuing the one the user's turn started on.
            "lane": {
                "provider": LLMProviderName.OPENROUTER,
                "model": "deepseek/deepseek-v4-flash-0731",
                "reasoning": {"effort": "low"},
                # The OpenRouter first-party pin. Dropping it load-balances the
                # run onto throttled resellers — the exact 429s it prevents.
                "provider_pin": {"provider": {"only": ["deepseek"]}},
                "max_input_tokens": 1_000_000,
            },
            "provider": "openrouter",
            "model": "deepseek/deepseek-v4-flash-0731",
            "model_kwargs": {"provider": {"only": ["deepseek"]}},
            "reasoning": {"effort": "low"},
            "plan_type": "pro",
            # The per-request token ceiling keys on this; a fresh id resets the
            # ceiling mid-conversation.
            "root_request_id": "rr-1",
            # The HIL intent judge grounds gated tool calls against these. A
            # resumed run that lost them judges against nothing — on the one path
            # where HIL is the whole point.
            "user_messages": ["send the invoice to bob"],
            "langfuse_trace_id": "tr-1",
        }

        assert safe_configurable(configurable) == configurable

    def test_drops_langgraph_runtime_keys(self) -> None:
        configurable = {
            "thread_id": "t",
            "checkpoint_ns": "ns",
            "__pregel_runtime": object(),
        }

        assert safe_configurable(cast(AgentConfigurable, configurable)) == {"thread_id": "t"}

    def test_drops_the_run_scoped_hil_replay_flag(self) -> None:
        configurable = {"thread_id": "t", "hil_resume_replay": True}

        assert safe_configurable(cast(AgentConfigurable, configurable)) == {"thread_id": "t"}

    def test_warns_and_drops_a_value_that_cannot_be_serialized(self) -> None:
        configurable = {"thread_id": "t", "model_kwargs": {"provider": object()}}

        with patch.object(log, "warning") as warn:
            kept = safe_configurable(cast(AgentConfigurable, configurable))

        assert kept == {"thread_id": "t"}
        assert warn.call_count == 1
        assert warn.call_args.kwargs["configurable_key"] == "model_kwargs"


class TestPrepareRunFromItem:
    """Materializing a DETACHED run — one that owns its own stream instead of sharing a comms turn's.

    deliver_to_executor's run starts only on a conversation no live run holds.
    """

    async def test_takes_the_lock_in_the_form_its_owner_reads_back(
        self, redis, stream_side
    ) -> None:
        """Written with the RAW client, not redis_cache.set: the wrapper JSON-encodes the string, and the quoted value never matches the raw read in get_lock_state — so the new run reads its OWN lock as foreign and leaves it wedged until the TTL."""
        prepared = await prepare_run_from_item(CONVERSATION, _item())

        assert prepared is not None
        run = prepared.run
        assert await redis.get(BUSY_KEY) == build_lock_value(run.stream_id, "task-7")
        assert await get_lock_state(CONVERSATION, run.stream_id, run.task_id) is LockState.OURS
        assert await redis.ttl(BUSY_KEY) == EXECUTOR_BUSY_TTL

    @pytest.mark.parametrize("resumes", [True, False])
    async def test_a_continuation_is_rebuilt_as_one_and_a_queued_run_never_is(
        self, redis, stream_side, resumes: bool
    ) -> None:
        item = _item(identity=_identity(resumes=resumes))
        assert item["resumes"] is resumes

        prepared = await prepare_run_from_item(CONVERSATION, item)

        assert prepared is not None
        assert prepared.run.resumes is resumes

    async def test_an_item_stored_before_continuations_is_never_one(
        self, redis, stream_side
    ) -> None:
        item = _item()
        del item["resumes"]

        prepared = await prepare_run_from_item(CONVERSATION, item)

        assert prepared is not None
        assert prepared.run.resumes is False

    async def test_a_rebuilt_run_is_the_same_analytics_fact_as_the_one_stored(
        self, redis, stream_side
    ) -> None:
        """A queue pop or HIL resume re-sends the run's lifecycle events as the same PostHog rows."""
        dispatched_at = datetime(2026, 10, 8, 6, 30, tzinfo=UTC)

        prepared = await prepare_run_from_item(
            CONVERSATION, _item(identity=_identity(dispatched_at=dispatched_at))
        )

        assert prepared is not None
        assert prepared.run.analytics_dedupe == Dedupe(key="task-7", occurred_at=dispatched_at)

    async def test_an_item_stored_before_dispatch_times_is_dispatched_now_in_utc(
        self, redis, stream_side
    ) -> None:
        """A naive time would be read in the worker's own zone, and Dedupe refuses one."""
        item = _item()
        del item["dispatched_at"]
        before = datetime.now(UTC)

        prepared = await prepare_run_from_item(CONVERSATION, item)

        assert prepared is not None
        assert prepared.run.dispatched_at.tzinfo is UTC
        assert prepared.run.dispatched_at >= before

    async def test_acquire_refuses_a_conversation_someone_else_holds(
        self, redis, stream_side
    ) -> None:
        """BUG: this SET was unconditional for every caller."""
        held = build_lock_value("live-stream", "task-0")
        await redis.set(BUSY_KEY, held)

        prepared = await prepare_run_from_item(CONVERSATION, _item())

        assert prepared is None
        assert await redis.get(BUSY_KEY) == held
        # No stream is minted either.
        stream_side.assert_not_called()

    async def test_acquire_takes_a_free_conversation(self, redis, stream_side) -> None:
        prepared = await prepare_run_from_item(CONVERSATION, _item())

        assert prepared is not None
        assert await redis.get(BUSY_KEY) == build_lock_value(prepared.run.stream_id, "task-7")
        assert await redis.ttl(BUSY_KEY) == EXECUTOR_BUSY_TTL

    async def test_a_run_without_a_task_id_owns_the_lock_it_took(self, redis, stream_side) -> None:
        item = _item(identity=_identity(task_id=None))

        prepared = await prepare_run_from_item(CONVERSATION, item)

        assert prepared is not None
        state = await get_lock_state(CONVERSATION, prepared.run.stream_id, prepared.run.task_id)
        assert state is LockState.OURS

    async def test_mints_a_fresh_stream_and_overrides_the_items_stale_one(
        self, redis, stream_side
    ) -> None:
        prepared = await prepare_run_from_item(CONVERSATION, _item())

        assert prepared is not None
        assert prepared.run.stream_id.startswith(QUEUED_STREAM_ID_PREFIX)
        assert prepared.run.stream_id != "old-stream"
        assert prepared.configurable["stream_id"] == prepared.run.stream_id
        assert prepared.task == "summarize my inbox"

    async def test_registers_a_session_pre_marked_spawned(self, redis, stream_side) -> None:
        """Nothing else registers one for a detached run — no chat_service turn owns it — and an unspawned session reads as "the executor never ran"."""
        prepared = await prepare_run_from_item(CONVERSATION, _item())

        assert prepared is not None
        session = get_session(prepared.run.stream_id)
        assert session is not None
        assert session.executor_spawned is True
        assert prepared.run.kind is RunKind.QUEUED
        assert prepared.run.is_queued is True

    async def test_opens_the_session_the_run_writes_to(self, redis, stream_side) -> None:
        prepared = await prepare_run_from_item(CONVERSATION, _item())

        assert prepared is not None
        stream_side.assert_called_once_with(prepared.run.stream_id, RunKind.QUEUED)

    async def test_carries_the_user_and_workflow_context_from_the_item(
        self, redis, stream_side
    ) -> None:
        prepared = await prepare_run_from_item(
            CONVERSATION,
            _item(
                configurable={
                    "user_id": "u1",
                    "email": "u1@x.com",
                    "user_name": "Uno",
                    "workflow_id": "wf-1",
                    "workflow_title": "Digest",
                    "workflow_delivery": WorkflowDelivery.SILENT,
                }
            ),
        )

        assert prepared is not None
        run = prepared.run
        assert run.user == AuthenticatedUser(user_id="u1", email="u1@x.com", name="Uno")
        assert run.conversation_id == CONVERSATION
        assert run.task_id == "task-7"
        assert run.user_message_id == "msg-1"
        assert run.workflow_id == "wf-1"
        assert run.workflow_title == "Digest"
        assert run.workflow_delivery is WorkflowDelivery.SILENT

    async def test_bot_message_id_threads_into_the_resumed_run(self, redis, stream_side) -> None:
        """A HIL resume continues the ORIGINAL turn's message: the resumed run and the browser both need that id, or the client opens a second placeholder and renders its own tool accordion beside the first."""
        item = _item(identity=_identity(bot_message_id="orig-msg-1"))

        prepared = await prepare_run_from_item(CONVERSATION, item)

        assert prepared is not None
        assert prepared.run.bot_message_id == "orig-msg-1"

    async def test_an_item_without_a_pause_has_no_bot_message_id(self, redis, stream_side) -> None:
        prepared = await prepare_run_from_item(CONVERSATION, _item())

        assert prepared is not None
        assert prepared.run.bot_message_id is None


@pytest.mark.regression
class TestRunItemCarriesWorkflowExecution:
    """The execution id exists only on the workflow task's wide event.

    A HIL resume rebuilds the run in some OTHER context (the approval request, the previous run's
    finalize), so the stored item has to carry it or the resumed run's calls are unattributable to
    the run.
    """

    async def test_the_item_records_the_execution_in_flight(self) -> None:
        from shared.py.wide_events import WorkflowContext, log, wide_task

        async with wide_task("workflow_execution"):
            log.set(workflow=WorkflowContext(id="wf-9", execution_id="exec-42"))
            item = build_run_item(
                task="do it",
                configurable={"user_id": "u1", "workflow_id": "wf-9"},
                identity=_identity(user_message_id=None),
            )

        assert item["workflow_execution_id"] == "exec-42"

    def test_a_run_supplies_its_own_execution_id_when_pausing(self) -> None:
        item = build_run_item(
            task="do it",
            configurable={"user_id": "u1", "workflow_id": "wf-9"},
            identity=_identity(user_message_id=None),
            workflow_execution_id="exec-42",
        )

        assert item["workflow_execution_id"] == "exec-42"

    async def test_a_resume_outside_any_boundary_still_knows_its_execution(
        self, redis, stream_side
    ) -> None:
        item = build_run_item(
            task="continue the task",
            configurable={"user_id": "u1", "workflow_id": "wf-9"},
            identity=_identity(user_message_id=None),
            workflow_execution_id="exec-42",
        )

        # No wide-event boundary here on purpose: this is the approval
        # request's context, where the workflow task's stamp never existed.
        prepared = await prepare_run_from_item(CONVERSATION, item)

        assert prepared is not None
        assert prepared.run.workflow_id == "wf-9"
        assert prepared.run.workflow_execution_id == "exec-42"


class TestReclaimDeadLock:
    """A run that died with its process must not hold its conversation for the lock's whole TTL."""

    _OLD = EXECUTOR_BUSY_TTL - EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS

    async def test_a_lock_whose_run_stopped_beating_is_freed(self, redis) -> None:
        await redis.set(BUSY_KEY, "s1:t1", ex=self._OLD)

        async with captured_wide_event() as event:
            assert await reclaim_dead_lock(CONVERSATION) is True

        assert await redis.get(BUSY_KEY) is None
        [warning] = event["warnings"]
        assert warning["msg"].endswith("Reclaimed the busy lock of an executor run that died")
        assert (warning["conversation_id"], warning["holder"]) == (CONVERSATION, "s1:t1")

    async def test_a_lock_in_its_last_second_is_old_enough(self, redis) -> None:
        """Redis rounds a sub-second TTL down to 0: that lock is at its oldest, not ageless."""
        await redis.set(BUSY_KEY, "s1:t1", px=300)

        assert await redis.ttl(BUSY_KEY) == 0
        assert await reclaim_dead_lock(CONVERSATION) is True

    async def test_a_beating_run_keeps_its_lock(self, redis) -> None:
        await redis.set(BUSY_KEY, "s1:t1", ex=self._OLD)
        await hold_run_alive(CONVERSATION, "s1:t1")

        assert await reclaim_dead_lock(CONVERSATION) is False
        assert await redis.get(BUSY_KEY) == "s1:t1"

    async def test_another_runs_beat_does_not_keep_a_dead_holder(self, redis) -> None:
        await redis.set(BUSY_KEY, "s1:t1", ex=self._OLD)
        await hold_run_alive(CONVERSATION, "s0:t0")

        assert await reclaim_dead_lock(CONVERSATION) is True

    @pytest.mark.parametrize(
        "ttl", [EXECUTOR_BUSY_TTL - EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS + 1, None]
    )
    async def test_a_lock_too_young_or_without_an_age_is_never_taken(
        self, redis, ttl: int | None
    ) -> None:
        """A run just started has not beaten yet: reclaiming it would run two executors at once."""
        await redis.set(BUSY_KEY, "s1:t1", ex=ttl)

        assert await reclaim_dead_lock(CONVERSATION) is False
        assert await redis.get(BUSY_KEY) == "s1:t1"

    async def test_no_lock_is_free(self, redis) -> None:
        assert await reclaim_dead_lock(CONVERSATION) is True

    async def test_a_parked_runs_liveness_lasts_its_park(self, redis) -> None:
        await hold_run_alive(CONVERSATION, "s1:t1", 9000)

        assert 8990 < await redis.ttl(f"{EXECUTOR_ALIVE_PREFIX}{CONVERSATION}:t1") <= 9000

    async def test_a_holder_kept_alive_keeps_its_lock_until_it_lets_go(self, redis) -> None:
        """Every holder, a run or a workflow's reservation, stays live only while it renews."""
        await redis.set(BUSY_KEY, "s1:t1", ex=self._OLD)

        with patch.object(eq, "EXECUTOR_ALIVE_BEAT_SECONDS", 0):
            alive = await keep_alive(CONVERSATION, "s1:t1")
            assert alive.get_name() == "executor_alive_beat"
            await redis.delete(f"{EXECUTOR_ALIVE_PREFIX}{CONVERSATION}:t1")
            for _ in range(20):
                await asyncio.sleep(0)
            assert await reclaim_dead_lock(CONVERSATION) is False
            alive.cancel()
            await asyncio.gather(alive, return_exceptions=True)

        # Its liveness lapses EXECUTOR_ALIVE_TTL after the last beat, and the lock that
        # beat renewed has aged as long by then.
        await redis.expire(BUSY_KEY, EXECUTOR_BUSY_TTL - EXECUTOR_ALIVE_TTL)
        await redis.delete(f"{EXECUTOR_ALIVE_PREFIX}{CONVERSATION}:t1")
        assert await reclaim_dead_lock(CONVERSATION) is True


class TestBreakHolderLock:
    async def test_deletes_only_on_value_match(self, redis) -> None:
        await redis.set(BUSY_KEY, "s1:t1", ex=99)
        assert await break_holder_lock(CONVERSATION, "s1:t1") is True
        assert await redis.get(BUSY_KEY) is None

    async def test_mismatched_value_is_never_stolen(self, redis) -> None:
        await redis.set(BUSY_KEY, "s1:t1", ex=99)
        assert await break_holder_lock(CONVERSATION, "s2:t9") is False
        assert await redis.get(BUSY_KEY) == "s1:t1"

    async def test_missing_key_is_false(self, redis) -> None:
        assert await break_holder_lock(CONVERSATION, "s:t") is False

    async def test_a_run_that_re_acquires_before_the_delete_keeps_its_lock(self, redis) -> None:
        await redis.set(BUSY_KEY, "s1:t1", ex=99)

        with patch.object(redis, "pipeline", new=_racing_pipeline(redis, "s2:t2")):
            broken = await break_holder_lock(CONVERSATION, "s1:t1")

        assert broken is False
        assert await redis.get(BUSY_KEY) == "s2:t2"


BeatPast = Callable[[float, str], Awaitable[None]]


class TestLivenessRenewal:
    """A holder renews while it lives; one that cannot prove it lives stops acting."""

    @pytest.fixture
    async def beat_past(self, monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[BeatPast]:
        """Run a holder's real beat until this much time has passed, then stop it."""
        loop_clock = LoopClock(monkeypatch)
        loop_clock.read_by(liveness)
        with time_machine.travel(datetime.now(UTC), tick=False) as wall:

            async def beat_past(seconds: float, lock_value: str) -> None:
                alive = await keep_alive(CONVERSATION, lock_value)
                await quiet()  # the beat has begun its first wait
                for _ in range(math.ceil(seconds / eq.EXECUTOR_ALIVE_BEAT_SECONDS)):
                    wall.shift(eq.EXECUTOR_ALIVE_BEAT_SECONDS)
                    loop_clock.move(eq.EXECUTOR_ALIVE_BEAT_SECONDS)
                    await quiet()
                alive.cancel()
                await asyncio.gather(alive, return_exceptions=True)

            yield beat_past

    @pytest.mark.regression
    async def test_a_run_outliving_its_locks_ttl_keeps_the_lock(
        self, redis, beat_past: BeatPast
    ) -> None:
        """The lock's TTL was set once at acquire: a run past it read as ended, and a second run could take the thread."""
        await redis.set(BUSY_KEY, "s1:t1", ex=30)

        await beat_past(60, "s1:t1")

        assert await redis.get(BUSY_KEY) == "s1:t1"
        assert await redis.ttl(BUSY_KEY) == EXECUTOR_BUSY_TTL

    async def test_a_beat_never_extends_another_holders_lock(
        self, redis, beat_past: BeatPast
    ) -> None:
        await redis.set(BUSY_KEY, "s2:t2", ex=30)

        await beat_past(40, "s1:t1")

        assert await redis.get(BUSY_KEY) is None

    async def test_a_beat_never_recreates_a_freed_lock(self, redis, beat_past: BeatPast) -> None:
        """A cancel deletes the lock while the run's beat is still going."""
        await beat_past(40, "s1:t1")

        assert await redis.get(BUSY_KEY) is None

    async def test_a_renewed_lock_still_reads_as_dead_once_its_holder_stops(self, redis) -> None:
        """Renewal resets the lock's age; liveness lapses EXECUTOR_ALIVE_TTL after the last beat, old enough to judge."""
        assert EXECUTOR_ALIVE_TTL >= EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS
        # The state EXECUTOR_ALIVE_TTL after the last beat: lock renewed then, liveness lapsed now.
        await redis.set(BUSY_KEY, "s1:t1", ex=EXECUTOR_BUSY_TTL - EXECUTOR_ALIVE_TTL)

        assert await reclaim_dead_lock(CONVERSATION) is True
        assert await redis.get(BUSY_KEY) is None

    async def test_a_failed_renewal_does_not_end_the_holders_liveness(self, redis) -> None:
        """One Redis blip once ended renewal for good, and the live run's lock later read as dead."""
        writes: list[str] = []

        async def _hold(conversation_id: str, lock_value: str, ttl_seconds: int = 0) -> None:
            writes.append(lock_value)
            if len(writes) in (2, 4):
                raise ConnectionError("redis blip")

        with (
            patch.object(eq, "EXECUTOR_ALIVE_BEAT_SECONDS", 0),
            patch.object(eq, "hold_run_alive", _hold),
        ):
            alive = await keep_alive(CONVERSATION, "s1:t1")
            for _ in range(50):
                await asyncio.sleep(0)
            renewing = not alive.done()
            alive.cancel()
            await asyncio.gather(alive, return_exceptions=True)

        assert renewing
        assert len(writes) > 5

    async def test_a_holder_that_cannot_prove_it_lives_is_cancelled_and_says_why(
        self, redis
    ) -> None:
        """Past the point its liveness could lapse, another run may take over: this one must stop."""
        writes: list[str] = []
        clock = iter([100.0, 112.345, 100.0 + EXECUTOR_ALIVE_GIVE_UP_SECONDS])

        async def _hold(conversation_id: str, lock_value: str, ttl_seconds: int = 0) -> None:
            writes.append(lock_value)
            if len(writes) > 1:
                raise ConnectionError("redis down")

        async def _holder() -> None:
            await keep_alive(CONVERSATION, "s1:t1")
            await asyncio.Event().wait()

        with (
            patch.object(eq, "EXECUTOR_ALIVE_BEAT_SECONDS", 0),
            patch.object(eq, "hold_run_alive", _hold),
            patch.object(liveness, "time", SimpleNamespace(monotonic=lambda: next(clock))),
        ):
            async with captured_wide_event() as event:
                holder = asyncio.create_task(_holder())
                with pytest.raises(asyncio.CancelledError, match="^executor liveness lost$"):
                    await asyncio.wait_for(holder, timeout=5)

        assert len(writes) == 3
        failures = [e for e in event["errors"] if e["msg"].endswith("holder's liveness")]
        assert [(e["unproven_seconds"], e["stopping_holder"]) for e in failures] == [
            (12.3, False),
            (float(EXECUTOR_ALIVE_GIVE_UP_SECONDS), True),
        ]
        assert failures[0]["msg"] == "Could not renew a holder's liveness"
        assert failures[0]["what"] == "executor"
        assert {
            (e["conversation_id"], e["holder"], e["error_type"], e["error"]) for e in failures
        } == {(CONVERSATION, "s1:t1", "ConnectionError", "redis down")}

    @pytest.mark.regression
    @pytest.mark.parametrize("save_fails", [False, True])
    async def test_a_finish_under_way_ends_on_its_own_when_liveness_can_no_longer_be_proven(
        self, redis, save_fails: bool
    ) -> None:
        """Regression for #1947 review: the beat's give-up cancelled the run in the middle of saving its finish."""
        gave_up = asyncio.Event()
        saved: list[str] = []
        writes: list[str] = []

        async def _hold(conversation_id: str, lock_value: str, ttl_seconds: int = 0) -> None:
            writes.append(lock_value)
            if len(writes) > 1:
                gave_up.set()
                raise ConnectionError("redis down")

        async def _finish() -> None:
            await gave_up.wait()
            # Long enough for the beat's cancel to reach the run that holds it.
            for _ in range(5):
                await asyncio.sleep(0)
            if save_fails:
                raise ValueError("store refused")
            saved.append("finish")

        cancels_owed: list[int] = []

        async def _run() -> None:
            alive = await keep_alive(CONVERSATION, "s1:t1")
            try:
                await eq.finish_while_alive(alive, _finish())
            finally:
                cancels_owed.append(run.cancelling())

        with (
            patch.object(eq, "EXECUTOR_ALIVE_BEAT_SECONDS", 0),
            patch.object(eq, "EXECUTOR_ALIVE_GIVE_UP_SECONDS", 0),
            patch.object(eq, "hold_run_alive", _hold),
        ):
            run = asyncio.create_task(_run())
            if save_fails:
                with pytest.raises(ValueError, match="store refused"):
                    await asyncio.wait_for(run, timeout=5)
            else:
                await asyncio.wait_for(run, timeout=5)

        assert saved == ([] if save_fails else ["finish"])
        assert not run.cancelled()
        # The beat's cancel was taken, not left owed to whatever scope the run sits in.
        assert cancels_owed == [0]

    @pytest.mark.regression
    @pytest.mark.parametrize("by", ["deadline", "cancel"])
    async def test_a_beat_that_gave_up_before_the_finish_takes_no_later_cancel_for_it(
        self, redis, by: str
    ) -> None:
        """Regression for #1947 review: a beat already stopped made the finish swallow a deadline or a shutdown."""
        ended: list[str] = []

        async def _finish() -> None:
            try:
                for _ in range(5):
                    await asyncio.sleep(0)
                ended.append("saved")
            except asyncio.CancelledError:
                ended.append("cancelled")
                raise

        gave_up_earlier = asyncio.ensure_future(asyncio.sleep(0))
        await gave_up_earlier

        if by == "deadline":
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(0):
                    await eq.finish_while_alive(gave_up_earlier, _finish())
        else:
            run = asyncio.create_task(eq.finish_while_alive(gave_up_earlier, _finish()))
            await asyncio.sleep(0)
            run.cancel()
            with pytest.raises(asyncio.CancelledError):
                await run
        await asyncio.sleep(0)

        assert ended == ["cancelled"]

    @pytest.mark.regression
    async def test_a_cancel_beside_the_beats_give_up_still_stops_the_finish(self, redis) -> None:
        """Regression for #1947 review: the beat's one uncancel swallowed a shutdown that landed with it."""
        ended: list[str] = []
        holder: list[asyncio.Task[None]] = []

        async def _finish() -> None:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                ended.append("cancelled")
                raise

        async def _beat_gives_up_as_a_shutdown_lands() -> None:
            await asyncio.sleep(0)
            holder[0].cancel()
            holder[0].cancel()

        async def _run() -> None:
            alive = asyncio.ensure_future(_beat_gives_up_as_a_shutdown_lands())
            await eq.finish_while_alive(alive, _finish())

        run = asyncio.create_task(_run())
        holder.append(run)

        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(run), timeout=5)
        assert ended == ["cancelled"]

    async def test_a_finish_under_way_is_still_cancelled_by_anyone_but_its_own_beat(
        self, redis
    ) -> None:
        started = asyncio.Event()
        ended: list[str] = []

        async def _finish() -> None:
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                ended.append("cancelled")

        alive = await keep_alive(CONVERSATION, "s1:t1")
        run = asyncio.create_task(eq.finish_while_alive(alive, _finish()))
        await started.wait()
        run.cancel()

        with pytest.raises(asyncio.CancelledError):
            await run
        await asyncio.sleep(0)
        assert ended == ["cancelled"]
        assert alive.cancelled() or alive.cancelling()

    async def test_a_cancel_after_the_beats_give_up_was_taken_stops_the_finish(self, redis) -> None:
        """The beat gives up once: whatever cancels the run next is a deadline or an abort."""
        ended: list[str] = []

        async def _finish() -> None:
            try:
                await never()
            finally:
                ended.append("cancelled")

        async def _run() -> None:
            await eq.finish_while_alive(gives_up, _finish())

        run = asyncio.create_task(_run())

        async def _gives_up() -> None:
            await quiet()
            run.cancel()

        gives_up = asyncio.create_task(_gives_up())
        await gives_up
        await quiet()
        assert not run.done()

        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        assert ended == ["cancelled"]

    @pytest.mark.regression
    async def test_a_stopping_process_lets_a_finish_under_way_end_however_often_it_is_cancelled(
        self, redis
    ) -> None:
        """The run had its answer: cut there, its lock was freed and the finished work queued to run again."""
        stopping, release = asyncio.Event(), asyncio.Event()
        stopping.set()
        saved: list[str] = []

        async def _finish() -> None:
            await release.wait()
            saved.append("finish")

        alive = await keep_alive(CONVERSATION, "s1:t1")
        with patch.object(eq, "shutdown_requested", return_value=stopping):
            run = asyncio.create_task(eq.finish_while_alive(alive, _finish()))
            for _ in range(2):
                await quiet()
                run.cancel()
            await quiet()
            assert not run.done()
            release.set()
            await run

        assert saved == ["finish"]
        assert run.cancelling() == 0
        assert alive.cancelled() or alive.cancelling()


class TestReadExecutorActivity:
    async def test_no_lock_reads_idle(self, redis) -> None:
        assert await eq.read_executor_activity(CONVERSATION) == ExecutorActivitySnapshot(
            ExecutorActivity.IDLE
        )

    async def test_a_live_holder_reads_running_with_its_task_and_holder(self, redis) -> None:
        await redis.set(BUSY_KEY, "s1:t1", ex=EXECUTOR_BUSY_TTL)
        await hold_run_alive(CONVERSATION, "s1:t1")

        assert await eq.read_executor_activity(CONVERSATION) == ExecutorActivitySnapshot(
            ExecutorActivity.RUNNING, "t1", "s1:t1"
        )

    async def test_a_live_holder_of_an_old_lock_still_reads_running(self, redis) -> None:
        """Liveness is read under the holder's own name: age alone never makes a beating run dead."""
        age = EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS + 5
        await redis.set(BUSY_KEY, "s1:t1", ex=EXECUTOR_BUSY_TTL - age)
        await hold_run_alive(CONVERSATION, "s1:t1")

        snapshot = await eq.read_executor_activity(CONVERSATION)

        assert snapshot.activity is ExecutorActivity.RUNNING

    async def test_a_dead_holder_reads_dead_with_its_task_and_holder(self, redis) -> None:
        age = EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS + 5
        await redis.set(BUSY_KEY, "s1:t1", ex=EXECUTOR_BUSY_TTL - age)

        assert await eq.read_executor_activity(CONVERSATION) == ExecutorActivitySnapshot(
            ExecutorActivity.DEAD, "t1", "s1:t1"
        )
