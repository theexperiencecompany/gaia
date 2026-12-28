"""Unit tests for deliver_to_executor's handoff to the background executor.

One invariant: work appended while a run is finalizing must still get a run.
The old run's carry reads the inbox exactly once, so an entry that lands after
that read and after the lock release would sit unseen until unrelated future
activity. The append is therefore followed by a recheck that starts a carry
run when the lock is free.
"""

import asyncio
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import UUID

import pytest

from app.agents.core.background import (
    executor_queue as eq,
    executor_runner as er,
)
from app.agents.core.background.executor_channel import ExecutorInbox
from app.agents.core.background.executor_queue import (
    PreparedQueuedTask,
    build_lock_value,
    get_lock_holder,
    release_lock_if_owned,
)
from app.agents.core.background.session import ExecutorRun, RunKind, get_session
from app.constants.agents import AgentTag, wrap_agent_payload
from app.constants.cache import (
    EXECUTOR_BUSY_PREFIX,
    EXECUTOR_BUSY_TTL,
    EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS,
)
from app.constants.chat import ConversationSource, TemporaryChat
from app.constants.executor import EXECUTOR_CARRY_TASK
from app.constants.llm_ledger import LlmJob
from app.constants.log_tags import LogTag
from app.models.agent_models import InboxEntry
from app.models.conversation_log_models import ConversationState, Reply, UserMessage
from app.models.user_models import AuthenticatedUser
from app.services.conversation.request_booking import Booking
from shared.py.wide_events import log
from tests.helpers import captured_wide_event, last_await
from tests.unit.services.conversation.log_helpers import settled
from tests.unit.services.conversation.runtime_doubles import Runtime

pytestmark = [
    pytest.mark.unit,
    pytest.mark.usefixtures("stored_conversation_source", "stored_conversation_app"),
]

CONVERSATION = "conv-1"
TASK = "summarize the thread"


@pytest.fixture(autouse=True)
def _carried_work_is_logged(conversation_runtime: Runtime) -> Iterator[AsyncMock]:
    """Accept every carry run's WorkStarted on the conversation log; the refusal has its own test."""
    with patch.object(er, "record_work_carried", AsyncMock(return_value=True)) as logged:
        yield logged


def _seams(*, started: list[bool]):
    """Patch deliver_to_executor's seams: run start (whose claim decides) and the inbox.

    started answers successive start attempts: False means a live run holds the conversation.
    """
    start = patch.object(er, "_start_executor_run", new_callable=AsyncMock, side_effect=started)
    append = patch.object(ExecutorInbox, "append", new_callable=AsyncMock)
    return start, append


class TestMidFinalizeWorkGetsARun:
    async def test_an_append_after_the_old_runs_carry_starts_a_carry_run(self) -> None:
        """Busy at entry (old run finalizing), free after the append (released, carry missed it)."""
        start, append = _seams(started=[False, True])
        with start as start_mock, append as append_mock:
            await er.deliver_to_executor(CONVERSATION, AuthenticatedUser(user_id="u1"), TASK)

        append_mock.assert_awaited_once()  # the work is never dropped from the inbox
        # ...nor left without a run to drain it
        assert [call.args[2] for call in start_mock.await_args_list] == [TASK, EXECUTOR_CARRY_TASK]

    @pytest.mark.regression
    async def test_the_wake_carry_run_still_continues_the_work_it_answers(self) -> None:
        """A carry run started by the post-append recheck joins the work that sent the task."""
        start, append = _seams(started=[False, True])
        with start as start_mock, append:
            await er.deliver_to_executor(
                CONVERSATION, AuthenticatedUser(user_id="u1"), TASK, continues="work-1"
            )

        assert start_mock.await_args_list[1].kwargs["continues"] == "work-1"

    async def test_a_live_run_absorbs_the_append_with_no_extra_start(self) -> None:
        start, append = _seams(started=[False, False])
        with start, append as append_mock:
            await er.deliver_to_executor(CONVERSATION, AuthenticatedUser(user_id="u1"), TASK)

        append_mock.assert_awaited_once()

    async def test_work_a_live_run_absorbs_names_the_work_it_continues(self) -> None:
        start, append = _seams(started=[False, False])
        with start, append as append_mock:
            await er.deliver_to_executor(
                CONVERSATION, AuthenticatedUser(user_id="u1"), TASK, continues="work-1"
            )

        assert append_mock.await_args.kwargs == {"continues": "work-1"}

    async def test_an_idle_conversation_starts_a_run_for_the_task_itself(self) -> None:
        start, append = _seams(started=[True])
        with start as start_mock, append as append_mock:
            await er.deliver_to_executor(
                CONVERSATION, AuthenticatedUser(user_id="u1"), TASK, continues="work-1"
            )

        start_mock.assert_awaited_once()
        assert start_mock.await_args.args[2] == TASK
        assert start_mock.await_args.kwargs["continues"] == "work-1"
        append_mock.assert_not_awaited()


class TestTaggedWorkArrivesFramed:
    async def test_an_idle_conversation_starts_a_run_for_the_framed_task(self) -> None:
        start, append = _seams(started=[True])
        with start as start_mock, append as append_mock:
            await er.deliver_to_executor(
                CONVERSATION, AuthenticatedUser(user_id="u1"), TASK, tag=AgentTag.HIL_DECISION
            )

        assert start_mock.await_args.args[2] == wrap_agent_payload(AgentTag.HIL_DECISION, TASK)
        append_mock.assert_not_awaited()

    async def test_a_live_run_absorbs_it_under_its_own_tag_framed_once(self) -> None:
        start, append = _seams(started=[False, False])
        with start, append as append_mock:
            await er.deliver_to_executor(
                CONVERSATION, AuthenticatedUser(user_id="u1"), TASK, tag=AgentTag.HIL_DECISION
            )

        assert append_mock.await_args.args[1:] == (TASK, AgentTag.HIL_DECISION)


class TestWorkLeftInTheInbox:
    async def test_an_idle_conversation_gets_the_entry_and_a_carry_run(self) -> None:
        # Kept in the inbox even when idle: a run that dies before its first step must not lose it.
        start, append = _seams(started=[True])
        with start as start_mock, append as append_mock:
            await er.leave_for_executor(
                CONVERSATION, AuthenticatedUser(user_id="u1"), TASK, tag=AgentTag.SUBAGENT_RESULT
            )

        append_mock.assert_awaited_once()
        assert append_mock.await_args.args[1:] == (TASK, AgentTag.SUBAGENT_RESULT)
        start_mock.assert_awaited_once()
        assert start_mock.await_args.args[2] == EXECUTOR_CARRY_TASK


class TestTheRealLockAndInbox:
    """The same invariant, driven through the real busy lock and the real inbox.

    The class above patches the seams that decide, so it pins the branch table
    and nothing else. This one reproduces the interleaving itself: the old run's
    whole finalize tail — its ownership-checked release and its one-time carry
    read — lands between the busy check and the append.
    """

    async def test_an_entry_landing_between_the_release_and_the_carry_gets_a_run(
        self, fake_redis
    ) -> None:
        await fake_redis.set(
            f"{EXECUTOR_BUSY_PREFIX}{CONVERSATION}",
            build_lock_value("stream-a", "task-a"),
            ex=EXECUTOR_BUSY_TTL,
        )
        old_run = ExecutorRun(
            stream_id="stream-a",
            conversation_id=CONVERSATION,
            user=AuthenticatedUser(user_id="u1"),
            kind=RunKind.QUEUED,
            task_id="task-a",
            user_message_id=None,
        )
        real_append = ExecutorInbox.append

        async def finalize_the_old_run_then_append(
            inbox: ExecutorInbox,
            entry_id: str,
            text: str,
            tag: AgentTag | None = None,
            *,
            continues: str | None = None,
        ) -> InboxEntry:
            await release_lock_if_owned(CONVERSATION, "stream-a", "task-a")
            await er._carry_pending_into_new_run(old_run, None)
            return await real_append(inbox, entry_id, text, tag, continues=continues)

        with (
            _real_lifecycle() as h,
            patch.object(ExecutorInbox, "append", finalize_the_old_run_then_append),
        ):
            await er.deliver_to_executor(
                CONVERSATION, AuthenticatedUser(user_id="u1"), TASK, workflow_execution_id="exec-1"
            )
            pending = await ExecutorInbox(CONVERSATION).read()

        h.spawn.assert_called_once()
        assert h.spawn.call_args.args[0].task == EXECUTOR_CARRY_TASK
        assert h.spawn.call_args.args[0].run.workflow_execution_id == "exec-1"
        # Left in the inbox on purpose: the new run's drain hook injects it and
        # retires it only once the thread holds it.
        assert [entry.text for entry in pending] == [TASK]


USER = AuthenticatedUser(user_id="u1", email="u1@x.com", name="Uno", timezone="Asia/Kolkata")
OTHER_RUN_LOCK = build_lock_value("other-stream", "task-9")
#: A lock taken long enough ago that its holder has had time to start renewing.
_OLD_LOCK_SECONDS = EXECUTOR_BUSY_TTL - EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS


@contextmanager
def _real_lifecycle() -> Generator[SimpleNamespace]:
    """Run the real busy lock and inbox over fakeredis, capturing only the spawned run."""
    with (
        patch.object(er, "_spawn_detached_run") as spawn,
    ):
        yield SimpleNamespace(spawn=spawn)


def _finished_run(**overrides: Any) -> ExecutorRun:
    fields: dict[str, Any] = {
        "stream_id": "stream-a",
        "conversation_id": CONVERSATION,
        "user": USER,
        "kind": RunKind.QUEUED,
        "task_id": "task-a",
        "user_message_id": None,
    }
    return ExecutorRun(**{**fields, **overrides})


class TestTheRunAnIdleConversationGets:
    """The run deliver_to_executor starts is built from the user alone and owns the lock it took."""

    async def test_it_carries_the_task_and_nothing_is_left_in_the_inbox(self, fake_redis) -> None:
        with _real_lifecycle() as h:
            await er.deliver_to_executor(CONVERSATION, USER, TASK, workflow_execution_id="exec-1")

        (prepared, conversation_id), _ = h.spawn.call_args
        assert (prepared.task, conversation_id) == (TASK, CONVERSATION)
        assert await ExecutorInbox(CONVERSATION).read() == []
        run = prepared.run
        assert (run.conversation_id, run.workflow_execution_id) == (CONVERSATION, "exec-1")
        assert UUID(run.task_id)
        assert await get_lock_holder(CONVERSATION) == build_lock_value(run.stream_id, run.task_id)

    async def test_it_acts_as_the_user_with_a_fresh_interactive_configurable(
        self, fake_redis
    ) -> None:
        with _real_lifecycle() as h:
            await er.deliver_to_executor(CONVERSATION, USER, TASK)

        configurable = h.spawn.call_args.args[0].configurable
        assert {k: configurable[k] for k in ("user_id", "email", "user_name")} == {
            "user_id": "u1",
            "email": "u1@x.com",
            "user_name": "Uno",
        }
        assert configurable["user_timezone"] == "Asia/Kolkata"
        assert configurable["thread_id"] == CONVERSATION
        assert configurable["execution_mode"] == "interactive"

    async def test_a_user_with_no_email_or_name_gets_empty_ones(self, fake_redis) -> None:
        with _real_lifecycle() as h:
            await er.deliver_to_executor(CONVERSATION, AuthenticatedUser(user_id="u1"), TASK)

        configurable = h.spawn.call_args.args[0].configurable
        assert (configurable["email"], configurable["user_name"]) == ("", "")

    async def test_work_for_a_busy_run_is_queued_under_its_own_id(self, fake_redis) -> None:
        await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}{CONVERSATION}", OTHER_RUN_LOCK)

        with _real_lifecycle() as h:
            await er.deliver_to_executor(CONVERSATION, USER, "first")
            await er.deliver_to_executor(CONVERSATION, USER, "second")

        h.spawn.assert_not_called()
        entries = await ExecutorInbox(CONVERSATION).read()
        assert [e.text for e in entries] == ["first", "second"]
        assert len({UUID(e.id) for e in entries}) == 2

    async def test_a_dead_holders_lock_is_reclaimed_and_the_task_gets_its_own_run(
        self, fake_redis
    ) -> None:
        """A run that died with its process stopped renewing: its lock must not hold the work back."""
        await fake_redis.set(
            f"{EXECUTOR_BUSY_PREFIX}{CONVERSATION}", OTHER_RUN_LOCK, ex=_OLD_LOCK_SECONDS
        )

        with _real_lifecycle() as h:
            await er.deliver_to_executor(CONVERSATION, USER, TASK)

        assert h.spawn.call_args.args[0].task == TASK
        assert await ExecutorInbox(CONVERSATION).read() == []

    async def test_a_holder_that_renews_keeps_the_conversation(self, fake_redis) -> None:
        """A live run, a parked one or a workflow's reservation: each renews, and keeps its lock."""
        await fake_redis.set(
            f"{EXECUTOR_BUSY_PREFIX}{CONVERSATION}", OTHER_RUN_LOCK, ex=_OLD_LOCK_SECONDS
        )
        await eq.hold_run_alive(CONVERSATION, OTHER_RUN_LOCK)

        with _real_lifecycle() as h:
            await er.deliver_to_executor(CONVERSATION, USER, TASK)

        h.spawn.assert_not_called()
        assert [e.text for e in await ExecutorInbox(CONVERSATION).read()] == [TASK]
        assert await get_lock_holder(CONVERSATION) == OTHER_RUN_LOCK


class TestTheUsersWordsACarryRunJudgesBy:
    """A run started outside a comms turn reads the user's recent turns, so auto mode can ground its calls."""

    async def _say(self, runtime: Runtime, *, user: list[str], shown: str) -> None:
        first, *rest = user
        await runtime.log.append(
            CONVERSATION, "u1", UserMessage(id="m1", text=first, surface=ConversationSource.WEB)
        )
        await runtime.log.append(
            CONVERSATION, "u1", Reply(id="r1", reply_id="r1", attempt_id="a1", text=shown)
        )
        # Settled: only a reply the user saw whole counts as shown.
        await runtime.log.append(CONVERSATION, "u1", settled("s1", ["m1"], through=1))
        for n, text in enumerate(rest, start=2):
            await runtime.log.append(
                CONVERSATION,
                "u1",
                UserMessage(id=f"m{n}", text=text, surface=ConversationSource.WEB),
            )

    async def test_it_carries_what_the_user_said_and_was_shown(
        self, fake_redis, conversation_runtime: Runtime
    ) -> None:
        await self._say(
            conversation_runtime,
            user=["draft a reply to Bob", "send it"],
            shown="Drafted the reply to Bob.",
        )

        with _real_lifecycle() as h:
            await er.deliver_to_executor(CONVERSATION, USER, TASK)

        configurable = h.spawn.call_args.args[0].configurable
        assert configurable["user_messages"] == ["draft a reply to Bob", "send it"]
        assert configurable["recent_conversation"] == [
            {"speaker": "user", "text": "draft a reply to Bob"},
            {"speaker": "assistant", "text": "Drafted the reply to Bob."},
            {"speaker": "user", "text": "send it"},
        ]

    async def test_a_message_landing_after_the_head_was_read_is_not_carried(
        self, fake_redis, conversation_runtime: Runtime
    ) -> None:
        """The run reads the log as it stood at the head it saw; later words are not what it was woken by."""
        await self._say(conversation_runtime, user=["draft a reply to Bob"], shown="Drafted.")
        read_state = conversation_runtime.log.state

        async def state_then_a_new_message(conversation_id: str, user_id: str) -> ConversationState:
            seen = await read_state(conversation_id, user_id)
            await conversation_runtime.log.append(
                conversation_id,
                user_id,
                UserMessage(id="late", text="send it to everyone", surface=ConversationSource.WEB),
            )
            return seen

        with (
            patch.object(conversation_runtime.log, "state", state_then_a_new_message),
            _real_lifecycle() as h,
        ):
            await er.deliver_to_executor(CONVERSATION, USER, TASK)

        configurable = h.spawn.call_args.args[0].configurable
        assert configurable["user_messages"] == ["draft a reply to Bob"]

    async def test_a_run_woken_inside_a_workflow_never_borrows_the_chats_words(
        self, fake_redis, conversation_runtime: Runtime
    ) -> None:
        """A wake from inside a workflow carries no id; the run is still the workflow's."""
        await self._say(conversation_runtime, user=["send it"], shown="Drafted.")
        log.reset()
        log.set(workflow={"execution_id": "exec-ambient"})

        with _real_lifecycle() as h:
            await er.deliver_to_executor(CONVERSATION, USER, TASK)

        prepared = h.spawn.call_args.args[0]
        assert prepared.run.workflow_execution_id == "exec-ambient"
        assert prepared.configurable.get("user_messages") is None
        assert prepared.configurable.get("recent_conversation") is None

    async def test_a_workflows_run_never_borrows_the_chats_words(
        self, fake_redis, conversation_runtime: Runtime
    ) -> None:
        """Chat turns authorize chat work; a workflow's run keeps to its own authorization."""
        await self._say(conversation_runtime, user=["send it"], shown="Drafted.")

        with _real_lifecycle() as h:
            await er.deliver_to_executor(CONVERSATION, USER, TASK, workflow_execution_id="exec-1")

        configurable = h.spawn.call_args.args[0].configurable
        assert configurable.get("user_messages") is None
        assert configurable.get("recent_conversation") is None


class TestTheSurfaceADetachedRunMetersOn:
    """A detached run is built from the user alone, so the conversation's surface is read for it."""

    @pytest.mark.regression
    async def test_a_chat_run_names_the_surface_its_conversation_lives_on(
        self, fake_redis, stored_conversation_source: AsyncMock
    ) -> None:
        """Regression: queued runs carried no conversation_source, so their spend metered as "system"."""
        with _real_lifecycle() as h:
            await er.deliver_to_executor(CONVERSATION, USER, TASK)

        configurable = h.spawn.call_args.args[0].configurable
        assert configurable["conversation_source"] == ConversationSource.TELEGRAM.value
        stored_conversation_source.assert_awaited_once_with(CONVERSATION, user_id="u1")

    async def test_a_workflows_run_keeps_no_chat_surface(self, fake_redis) -> None:
        with _real_lifecycle() as h:
            await er.deliver_to_executor(CONVERSATION, USER, TASK, workflow_execution_id="exec-1")

        assert h.spawn.call_args.args[0].configurable.get("conversation_source") is None

    async def test_a_conversation_with_no_stored_source_names_none(
        self, fake_redis, stored_conversation_source: AsyncMock
    ) -> None:
        stored_conversation_source.return_value = None

        with _real_lifecycle() as h:
            await er.deliver_to_executor(CONVERSATION, USER, TASK)

        assert h.spawn.call_args.args[0].configurable.get("conversation_source") is None

    @pytest.mark.parametrize("opened_by", ["grant-1", None])
    async def test_a_run_in_a_conversation_an_app_opened_is_held_as_its_asks_are(
        self, fake_redis, stored_conversation_app: AsyncMock, opened_by: str | None
    ) -> None:
        stored_conversation_app.return_value = opened_by

        with _real_lifecycle() as h:
            await er.deliver_to_executor(CONVERSATION, USER, TASK)

        configurable = h.spawn.call_args.args[0].configurable
        assert configurable.get("connected_app_grant_id") == opened_by
        stored_conversation_app.assert_awaited_once_with(CONVERSATION, user_id="u1")

    @pytest.mark.parametrize("kind", [TemporaryChat.WITHOUT_MEMORY, None])
    async def test_a_run_in_a_temporary_chat_knows_it_is_in_one(
        self, fake_redis, stored_conversation_app: AsyncMock, kind: TemporaryChat | None
    ) -> None:
        read = AsyncMock(return_value=kind)
        with (
            patch.object(er.conversation_repository, "temporary_kind", read),
            _real_lifecycle() as h,
        ):
            await er.deliver_to_executor(CONVERSATION, USER, TASK)

        assert h.spawn.call_args.args[0].configurable.get("temporary") == kind
        read.assert_awaited_once_with(CONVERSATION, user_id="u1")


class TestCarryingPendingWork:
    """A finished run's leftover inbox work gets a fresh run of its own — never a stolen lock."""

    async def test_the_carry_run_continues_the_finished_runs_conversation_and_workflow(
        self, fake_redis
    ) -> None:
        await ExecutorInbox(CONVERSATION).append("e1", "book the flight")

        with _real_lifecycle() as h:
            await er._carry_pending_into_new_run(
                _finished_run(workflow_execution_id="exec-7"), None
            )

        prepared = h.spawn.call_args.args[0]
        assert prepared.task == EXECUTOR_CARRY_TASK
        assert prepared.run.conversation_id == CONVERSATION
        assert prepared.run.workflow_execution_id == "exec-7"
        assert prepared.configurable["user_id"] == "u1"

    async def test_a_carry_never_takes_a_lock_another_run_holds(self, fake_redis) -> None:
        await fake_redis.set(f"{EXECUTOR_BUSY_PREFIX}{CONVERSATION}", OTHER_RUN_LOCK)
        await ExecutorInbox(CONVERSATION).append("e1", "book the flight")

        with _real_lifecycle() as h:
            await er._carry_pending_into_new_run(_finished_run(), None)

        h.spawn.assert_not_called()
        assert await get_lock_holder(CONVERSATION) == OTHER_RUN_LOCK
        assert [e.id for e in await ExecutorInbox(CONVERSATION).read()] == ["e1"]

    async def test_a_failed_carry_is_recorded_and_never_raises(self, fake_redis) -> None:
        with (
            patch.object(ExecutorInbox, "read", AsyncMock(side_effect=ConnectionError("down"))),
        ):
            async with captured_wide_event() as event:
                await er._carry_pending_into_new_run(_finished_run(), None)

        (error,) = event["errors"]
        assert error["msg"] == f"{LogTag.AGENT} Could not carry pending work into a new run"
        assert (error["conversation_id"], error["error_type"]) == (CONVERSATION, "ConnectionError")


class TestARunTheLogRefuses:
    async def test_a_stopped_conversation_starts_no_carry_run_and_frees_what_it_claimed(
        self, fake_redis, _carried_work_is_logged: AsyncMock
    ) -> None:
        _carried_work_is_logged.return_value = False
        prepared: list[PreparedQueuedTask] = []
        prepare = er._prepare_executor_run

        async def remembered(*args: Any, **kwargs: Any) -> PreparedQueuedTask | None:
            run = await prepare(*args, **kwargs)
            if run is not None:
                prepared.append(run)
            return run

        with (
            patch.object(er, "_prepare_executor_run", remembered),
            patch.object(er, "_spawn_detached_run") as spawn,
        ):
            started = await er._start_executor_run(
                CONVERSATION, AuthenticatedUser(user_id="u1"), TASK
            )
        assert started is False
        spawn.assert_not_called()
        (run,) = prepared
        assert get_session(run.run.stream_id) is None
        assert await get_lock_holder(CONVERSATION) is None


class TestWhatACarryRunIsBookedUnder:
    """One message's cost runs on through the approval it waited for."""

    @pytest.mark.regression
    async def test_a_run_continuing_work_is_booked_under_what_asked_for_it(
        self, fake_redis
    ) -> None:
        """An approved email booked its send as a new chat, whatever the work it came from was."""
        found = AsyncMock(return_value=Booking("conv-1:todo:run_1", LlmJob.EMAIL_THREAD))
        with (
            patch.object(er, "booking_of_work", found),
            patch.object(er, "_spawn_detached_run") as spawn,
        ):
            await er._start_executor_run(
                CONVERSATION, AuthenticatedUser(user_id="u1"), TASK, continues="t-asked"
            )

        found.assert_awaited_once_with(CONVERSATION, "u1", "t-asked")
        run = spawn.call_args.args[0].configurable
        assert (run["booked_request_id"], run["job"]) == ("conv-1:todo:run_1", LlmJob.EMAIL_THREAD)

    async def test_a_run_continuing_nothing_is_a_request_of_its_own(
        self, fake_redis, _carried_work_is_logged: AsyncMock
    ) -> None:
        """Named by its own work, as the turn that delivers it will find it."""
        with patch.object(er, "_spawn_detached_run") as spawn:
            await er._start_executor_run(CONVERSATION, AuthenticatedUser(user_id="u1"), TASK)

        run = spawn.call_args.args[0].configurable
        task_id = last_await(_carried_work_is_logged).args[2]
        assert run["booked_request_id"] == f"{CONVERSATION}:work:{task_id}"
        assert "job" not in run


@pytest.mark.regression
async def test_work_handed_over_while_the_process_stops_is_run_by_the_next_one(fake_redis) -> None:
    """A run started past the shutdown's deadline died with the process, its work open and unread."""
    stopping = asyncio.Event()
    stopping.set()
    with (
        patch.object(er, "shutdown_requested", return_value=stopping),
        patch.object(er, "queue_continuation", new_callable=AsyncMock) as queued,
        patch.object(er, "_spawn_detached_run") as spawn,
    ):
        assert await er._start_executor_run(CONVERSATION, AuthenticatedUser(user_id="u1"), TASK)

    spawn.assert_not_called()
    conversation_id, item = last_await(queued).args
    assert (conversation_id, item["task"], item["resumes"]) == (CONVERSATION, TASK, False)
    # The hold it took on the chat passes to that run.
    holder = await get_lock_holder(CONVERSATION)
    assert holder is not None
    assert holder.startswith(f"{item['paused_stream_id']}:")
    assert get_session(str(item["paused_stream_id"])) is None
