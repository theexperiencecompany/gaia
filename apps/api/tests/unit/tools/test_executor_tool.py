"""Unit tests for the comms → executor handoff (app/agents/tools/executor_tool.py).

Redis is real (fakeredis) so the busy-lock and inbox mechanics under test run for
real; the only mocked boundaries are the executor graph itself
(run_executor_background) and the WebSocket fan-out.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from datetime import UTC, datetime, timedelta
import json
import re
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import fakeredis.aioredis
from langchain_core.messages import ToolCall, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
import pytest

from app.agents.core.background import executor_queue, running_registry, work_cancel
from app.agents.core.background.executor_channel import ExecutorInbox
from app.agents.core.background.executor_queue import release_lock_if_owned, try_acquire_lock
from app.agents.core.background.run_stop import request_stop, stop_requested
from app.agents.core.background.running_registry import RunningSubagents
from app.agents.core.background.session import get_session, teardown_session
from app.agents.core.background.work_cancel import cancel_named_work
from app.agents.core.comms_ledger import (
    Closing,
    Closure,
    close_ledger,
    drain,
    open_ledger,
)
from app.agents.core.subagents.subagent_runner import compose_executor_brief
from app.agents.tools import executor_tool
from app.agents.tools.executor_tool import (
    NOTHING_NEW_ASKED,
    call_executor,
    cancel_executor,
    tools,
)
from app.constants.agents import AgentTag, TimeHorizon
from app.constants.cache import (
    EXECUTOR_BUSY_PREFIX,
    EXECUTOR_BUSY_TTL,
    EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS,
    EXECUTOR_INBOX_PREFIX,
)
from app.constants.hil import EXECUTOR_INBOX_TTL
from app.constants.log_tags import LogTag
from app.constants.waits import WaitCondition, WaiterKind
from app.core.websocket_manager import websocket_manager
from app.db.redis import AsyncRedisCommands, redis_cache
from app.db.repositories.playbooks import playbook_repository
from app.models.agent_config import RunUserMissingError, StepTurnRef
from app.models.agent_models import InboxEntry, RunningSubagent
from app.models.conversation_log_models import (
    ApprovalRequested,
    CancelWork,
    StopBy,
    StopRequested,
    WorkStarted,
)
from app.models.ownership_models import ExecutorIntent
from app.models.playbook_models import PlaybookDocument, PlaybookRunStatus, ToolStep
from app.models.wait_models import WaitDocument
from app.models.work_cancel_models import WorkCancelled
from app.services import conversation_stop_service
from app.services.browser.store import save_record
from app.services.conversation import runtime
from app.services.conversation.log import accept
from app.services.conversation.running_work import RunningWork
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.work_log import (
    record_approval_requested,
    record_work_carried,
    record_work_started,
)
from app.utils import background_tasks
from tests._harness.waits import quiet
from tests.helpers import disconnect_pool
from tests.unit.services.browser.conftest import record as browser_record
from tests.unit.services.conversation.log_helpers import SEND_EMAIL, user
from tests.unit.services.conversation.runtime_doubles import RecordingEffects, Runtime
from tests.work_cancel_fakes import (
    EXECUTOR_STREAM,
    SUBAGENT_STREAM,
    seed_live_work,
)


def tool_function(tool_obj: BaseTool) -> Callable[..., Awaitable[str]]:
    """Call the undecorated coroutine behind a @tool.

    Called directly instead of ainvoke so a test never opens a LangSmith
    trace: langsmith.utils.get_env_var is lru_cached, so a fixture that
    disabled tracing would poison every later test in the same worker.
    """
    coroutine = cast(StructuredTool, tool_obj).coroutine
    assert coroutine is not None
    return cast(Callable[..., Awaitable[str]], coroutine)


run_call_executor = tool_function(call_executor)
run_cancel_executor = tool_function(cancel_executor)


#: What call_executor_with sends for the intent fields a test does not care about.
DEFAULT_TEST_INTENT = ExecutorIntent(
    desired_outcome="the task is done", time_horizon=TimeHorizon.ONE_SHOT
)


async def call_executor_with(
    config: RunnableConfig,
    task: str,
    acceptance_criteria: list[str] | None = None,
    **kwargs: Any,
) -> str:
    """Call call_executor with its required brief fields provided.

    Tests that don't care about them pass generic values so they exercise the
    dispatch path, not the schema.
    """
    if acceptance_criteria is None:
        acceptance_criteria = []
    kwargs.setdefault("desired_outcome", DEFAULT_TEST_INTENT.desired_outcome)
    kwargs.setdefault("time_horizon", DEFAULT_TEST_INTENT.time_horizon)
    kwargs.setdefault("tool_call_id", "call_1")
    kwargs.setdefault("for_messages", [1])
    kwargs.setdefault("ack", "On it.")
    kwargs.setdefault("integration_ids", [])
    return await run_call_executor(
        config=config,
        task=task,
        acceptance_criteria=acceptance_criteria,
        **kwargs,
    )


CONVERSATION_ID = "conv-1"
LOCK_KEY = f"{EXECUTOR_BUSY_PREFIX}{CONVERSATION_ID}"
INBOX_KEY = f"{EXECUTOR_INBOX_PREFIX}{CONVERSATION_ID}"


def inbox() -> ExecutorInbox:
    """Read the conversation's inbox through the same class the tool writes with."""
    return ExecutorInbox(CONVERSATION_ID)


def config_for(stream_id: str | None = "stream-1", **overrides: Any) -> RunnableConfig:
    """Build a comms-agent RunnableConfig shaped like the one build_agent_config produces."""
    configurable: dict[str, Any] = {
        "thread_id": CONVERSATION_ID,
        "user_id": "user-1",
        "email": "u@example.com",
        "user_name": "Dev",
        "user_message_id": "umsg-1",
    }
    if stream_id is not None:
        configurable["stream_id"] = stream_id
    configurable.update(overrides)
    return {"configurable": configurable}


_turn_steps: dict[str, StepTurnRef] = {}


async def turn_config(
    stream_id: str | None = "stream-1", *, conversation_id: str = CONVERSATION_ID, **overrides: Any
) -> RunnableConfig:
    """Return config_for inside the step's attempt answering one message, as comms always dispatches."""
    if conversation_id not in _turn_steps:
        ports = runtime_ports()
        asked = await accept(ports, conversation_id, "user-1", user("m0"))
        claim = await ports.log.claim(conversation_id, "user-1")
        assert claim is not None
        seq = asked.appended.logged.seq
        _turn_steps[conversation_id] = {
            "epoch": claim.epoch,
            "batch_start": seq,
            "cause_through": seq,
            "answers": ["m0"],
            "asked": True,
        }
    return config_for(
        stream_id,
        thread_id=conversation_id,
        conversation_step=_turn_steps[conversation_id],
        **overrides,
    )


async def hold_lock(redis: AsyncRedisCommands, lock_value: str) -> None:
    """Have the conversation's executor busy with lock_value's task, logged as live work like every run."""
    await redis.set(LOCK_KEY, lock_value, ex=EXECUTOR_BUSY_TTL)
    await accept(runtime_ports(), CONVERSATION_ID, "user-1", user("m-held"))
    assert await record_work_carried(CONVERSATION_ID, "user-1", lock_value.split(":", 1)[1])


class _CancellingEffects(RecordingEffects):
    """The recording effects, cancelling for real what a logged Stop's CancelWork names."""

    async def cancel_work(
        self, conversation_id: str, user_id: str, cancel: CancelWork
    ) -> WorkCancelled:
        await super().cancel_work(conversation_id, user_id, cancel)
        return await cancel_named_work(
            conversation_id,
            user_id,
            cancel.task_ids,
            approval_ids=cancel.approval_ids,
            by=cancel.by,
        )


@pytest.fixture(autouse=True)
def _cancelling_conversation_runtime(monkeypatch: pytest.MonkeyPatch) -> Runtime:
    """Install a runtime whose effects cancel named work; the shared conversation_runtime cannot."""
    rt = Runtime(effects=_CancellingEffects())
    monkeypatch.setattr(runtime._Installed, "ports", rt.ports)
    _turn_steps.clear()
    return rt


async def stopping(
    *joined: str,
    running: str = "running-task",
    approvals: Sequence[str] = (),
    detached: Sequence[str] = (),
    user_id: str = "user-1",
    **overrides: Any,
) -> RunnableConfig:
    """Return the config of an attempt answering a new message while running works, as the step runs it.

    joined are tasks handed to running; approvals are what it waits on; detached is logged work of its own.
    """
    ports = runtime_ports()
    await accept(ports, CONVERSATION_ID, user_id, user("m1"))
    assert await record_work_carried(CONVERSATION_ID, user_id, running)
    for task_id in detached:
        assert await record_work_carried(CONVERSATION_ID, user_id, task_id, detached=True)
    for approval_id in approvals:
        await record_approval_requested(
            CONVERSATION_ID,
            user_id,
            ApprovalRequested(
                id=f"approval:{approval_id}",
                task_id=running,
                approval_id=approval_id,
                description=SEND_EMAIL,
                expires_at=None,
            ),
        )
    asked = await accept(ports, CONVERSATION_ID, user_id, user("m2"))
    claim = await ports.log.claim(CONVERSATION_ID, user_id)
    assert claim is not None
    seq = asked.appended.logged.seq
    step: StepTurnRef = {
        "epoch": claim.epoch,
        "batch_start": seq,
        "cause_through": seq,
        "answers": ["m2"],
        "asked": True,
    }
    for task_id in joined:
        assert await record_work_started(
            step, CONVERSATION_ID, user_id, task_id, joins="running-task"
        )
    return config_for(conversation_step=step, **overrides)


async def logged(kind: type[Any]) -> list[Any]:
    """Return the conversation's logged entries of one kind, oldest first."""
    entries = await runtime_ports().log.read_after(CONVERSATION_ID, "user-1", 0)
    return [item.entry for item in entries if isinstance(item.entry, kind)]


def task_id_from(response: str) -> str:
    return response.split("task_id: ")[1].split(")", maxsplit=1)[0]


async def drain_background_tasks() -> None:
    """Let the spawned asyncio task run to completion and fire its done callback."""
    for _ in range(3):
        await asyncio.sleep(0)


@pytest.fixture(autouse=True)
async def fake_redis(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[AsyncRedisCommands]:
    """Patch the module singleton's client so every layer below sees one real Redis."""
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(redis_cache, "redis", client)
    # Typed as the app types its own client: redis-py's shared stubs make every await ambiguous.
    yield cast(AsyncRedisCommands, client)
    await client.flushall()
    await disconnect_pool(client)


@pytest.fixture(autouse=True)
def elsewhere(monkeypatch: pytest.MonkeyPatch) -> list[RunningWork]:
    """Stand in for the store's list of what user-1 has running outside this conversation."""
    running: list[RunningWork] = []

    async def running_elsewhere(user_id: str, conversation_id: str) -> list[RunningWork]:
        assert (user_id, conversation_id) == ("user-1", CONVERSATION_ID)
        return list(running)

    monkeypatch.setattr(executor_tool, "running_elsewhere", running_elsewhere)
    return running


@pytest.fixture(autouse=True)
def open_questions(monkeypatch: pytest.MonkeyPatch) -> dict[str, WaitDocument]:
    """Stand in for the waits store: each conversation's open question, taken once."""
    questions: dict[str, WaitDocument] = {}

    async def chat_question_answered(
        user_id: str,
        conversation_id: str,
        seq: int,
        answer_words: str,
        choice: str | None,
        requests: list[str],
    ) -> WaitDocument | None:
        asked = questions.get(conversation_id)
        return None if asked is None or asked.user_id != user_id else asked

    async def close_question(question: WaitDocument, via: str) -> bool:
        assert via == "reply"
        return questions.pop(question.subject_id, None) is not None

    monkeypatch.setattr(executor_tool, "chat_question_answered", chat_question_answered)
    monkeypatch.setattr(executor_tool, "close_question", close_question)
    return questions


def _question(text: str, asked_ago: timedelta = timedelta(minutes=5)) -> WaitDocument:
    return WaitDocument(
        id="c75de8c1b7c3ae5252091267",
        user_id="user-1",
        condition=WaitCondition.QUESTION_ANSWERED,
        subject_id=CONVERSATION_ID,
        subject_name=text,
        waiter=WaiterKind.CHAT,
        waiter_id=CONVERSATION_ID,
        created_at=datetime.now(UTC) - asked_ago,
    )


@pytest.fixture(autouse=True)
def _clean_sessions() -> Iterator[None]:
    yield
    for stream_id in ("stream-1", "stream-2", "new-stream", ""):
        teardown_session(stream_id)


@pytest.fixture
def spawned_runs(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Replace the executor graph run — the one genuine external boundary here."""
    calls: list[dict[str, Any]] = []

    async def fake_run_executor_background(
        *, run: Any, task: str, configurable: dict[str, Any]
    ) -> None:
        calls.append({"run": run, "task": task, "configurable": configurable})

    monkeypatch.setattr(executor_tool, "run_executor_background", fake_run_executor_background)
    return calls


@pytest.fixture
def fast_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    """Scale the redirect wait budget down, preserving DETECT < WAIT."""
    monkeypatch.setattr(executor_tool, "REDIRECT_CANCEL_DETECT_S", 0.1)
    monkeypatch.setattr(executor_tool, "REDIRECT_CANCEL_WAIT_S", 0.5)
    monkeypatch.setattr(executor_tool, "REDIRECT_CANCEL_POLL_S", 0.01)


@pytest.fixture
def redirect_budget(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record the budget the redirect loop spends instead of actually sleeping it.

    The loop's clock accumulates REDIRECT_CANCEL_POLL_S rather than reading the
    wall, so summing the requested delays is exact where timing the call flaked
    on a loaded runner.
    """
    slept: list[float] = []

    async def record(delay: float) -> None:
        if delay > 0:  # a zero sleep is a cooperative yield (the log doubles do it), not budget
            slept.append(delay)
        await quiet()  # still give way, so the loop interleaves as it would

    monkeypatch.setattr(asyncio, "sleep", record)
    return slept


@pytest.fixture
def release_lock_on_attempt(
    monkeypatch: pytest.MonkeyPatch,
    fake_redis: AsyncRedisCommands,
) -> Callable[[int], None]:
    """Free the busy lock on the N-th try_acquire_lock call.

    The redirect poll loop calls try_acquire_lock once per POLL iteration, so a
    release tied to the attempt count lands at a fixed waited value (attempt K
    with the pre-redirect attempt at #1 gives redirect wait (K-2)*POLL) —
    deterministic by construction, replacing real-time releaser tasks.
    """

    state = {"attempt": 0, "release": -1}

    async def attempt(lock_key: str) -> None:
        state["attempt"] += 1
        if state["attempt"] == state["release"]:
            await fake_redis.delete(lock_key)

    async def wrapped_claim(conversation_id: str, lock_value: str) -> bool:
        await attempt(f"{EXECUTOR_BUSY_PREFIX}{conversation_id}")
        return await executor_queue.claim_conversation(conversation_id, lock_value)

    async def wrapped_acquire(lock_key: str, lock_value: str) -> bool:
        await attempt(lock_key)
        return await try_acquire_lock(lock_key, lock_value)

    monkeypatch.setattr(executor_tool, "claim_conversation", wrapped_claim)
    monkeypatch.setattr(executor_tool, "try_acquire_lock", wrapped_acquire)

    def schedule(release_attempt: int) -> None:
        state["release"] = release_attempt

    return schedule


@pytest.fixture(autouse=True)
def closed_ledger_approvals(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """List which conversations had their ledger approvals closed."""
    mock = AsyncMock(return_value=[])
    monkeypatch.setattr(work_cancel, "cancel_ledger_approvals", mock)
    return mock


@pytest.fixture
def broadcast(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mock = AsyncMock()
    monkeypatch.setattr(websocket_manager, "broadcast_to_user", mock)
    return mock


# ── call_executor: dispatch ──────────────────────────────────────────


class TestQuestionAnsweringHandoff:
    """The user's reply answers an open question only when it really answers it."""

    async def _dispatched_brief(
        self,
        spawned_runs: list[dict[str, Any]],
        task: str = "delete all 3 todos",
        *,
        said: str = "yes",
    ) -> str:
        await call_executor_with(
            config=await turn_config(user_request=said), task=task, answer_words=said or None
        )
        await drain_background_tasks()
        return str(spawned_runs[-1]["task"])

    async def test_the_newest_handled_message_holding_the_answer_closes_its_question(
        self, fake_redis: AsyncRedisCommands, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Message 8 adds a request; the words that answer the question sit in message 7."""
        asked = _question("Which calendar?")
        read = AsyncMock(side_effect=lambda _u, _c, seq, *_rest: asked if seq == 7 else None)
        monkeypatch.setattr(executor_tool, "chat_question_answered", read)
        closed = AsyncMock()
        monkeypatch.setattr(executor_tool, "close_question", closed)
        await call_executor_with(
            config=await turn_config(user_request="work please"),
            task="book it",
            for_messages=[7, 8],
            answer_words="work",
            choice="Work",
            requests=["book it"],
        )

        assert [call.args for call in read.await_args_list] == [
            ("user-1", CONVERSATION_ID, seq, "work", "Work", ["book it"]) for seq in (8, 7)
        ]
        closed.assert_awaited_once_with(asked, "reply")

    @pytest.mark.parametrize(
        ("for_messages", "answer_words"), [([], "yes"), ([3], None)], ids=["no-message", "no-words"]
    )
    async def test_no_question_is_read_without_a_message_and_the_words_that_answer(
        self,
        fake_redis: AsyncRedisCommands,
        monkeypatch: pytest.MonkeyPatch,
        for_messages: list[int],
        answer_words: str | None,
    ) -> None:
        read = AsyncMock(return_value=None)
        monkeypatch.setattr(executor_tool, "chat_question_answered", read)

        await call_executor_with(
            config=await turn_config(user_request="yes"),
            task="book it",
            for_messages=for_messages,
            answer_words=answer_words,
        )

        read.assert_not_awaited()

    @pytest.mark.parametrize(
        "dispatched",
        [AsyncMock(side_effect=RuntimeError("redis down")), AsyncMock(return_value=None)],
        ids=["failed", "stopped"],
    )
    async def test_an_answer_no_run_took_leaves_the_question_open(
        self,
        fake_redis: AsyncRedisCommands,
        open_questions: dict[str, WaitDocument],
        dispatched: AsyncMock,
    ) -> None:
        open_questions[CONVERSATION_ID] = _question("Which night works, Tuesday or Wednesday?")
        if dispatched.side_effect is None:
            dispatched.return_value = executor_tool._NOT_STARTED_STOPPED

        with patch.object(executor_tool, "_dispatch_executor", dispatched):
            await call_executor_with(
                config=await turn_config(user_request="tuesday please"), task="book it"
            )

        assert CONVERSATION_ID in open_questions

    async def test_a_dispatch_with_no_recorded_answer_answers_nothing(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        open_questions: dict[str, WaitDocument],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A new request beside an open question never answers it (#2278)."""
        open_questions[CONVERSATION_ID] = _question("Delete all 3 todos?")
        monkeypatch.setattr(executor_tool, "chat_question_answered", AsyncMock(return_value=None))

        brief = await self._dispatched_brief(spawned_runs, said="what is the weather?")

        assert "This answers your question" not in brief
        assert CONVERSATION_ID in open_questions

    async def test_a_reply_that_answers_the_question_frames_the_dispatch_as_its_answer(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        open_questions: dict[str, WaitDocument],
    ) -> None:
        open_questions[CONVERSATION_ID] = _question("Which night works, Tuesday or Wednesday?")

        answered = await self._dispatched_brief(
            spawned_runs, "book it for tuesday", said="tuesday please"
        )
        await release_lock_if_owned(CONVERSATION_ID, "stream-1", spawned_runs[-1]["run"].task_id)
        later = await self._dispatched_brief(spawned_runs)

        assert 'This answers your question "Which night works, Tuesday or Wednesday?"' in answered
        assert "book it for tuesday" in answered
        assert "This answers your question" not in later


class TestCallExecutorDispatch:
    async def test_spawns_executor_and_reports_its_task_id(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        response = await call_executor_with(config=await turn_config(), task="check my calendar")
        await drain_background_tasks()

        assert len(spawned_runs) == 1
        run = spawned_runs[0]["run"]
        assert spawned_runs[0]["task"] == compose_executor_brief(
            "check my calendar", [], intent=DEFAULT_TEST_INTENT
        )
        assert run.task_id == task_id_from(response)
        assert run.stream_id == "stream-1"
        assert run.conversation_id == CONVERSATION_ID
        assert run.user_message_id == "umsg-1"
        assert run.user.user_id == "user-1"
        assert run.kind.value == "live"
        session = get_session("stream-1")
        assert session is not None and session.executor_spawned is True

    async def test_the_run_is_handed_the_integrations_comms_named(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        config = await turn_config()

        await call_executor_with(config=config, task="any new mail?", integration_ids=["gmail"])
        await drain_background_tasks()

        assert spawned_runs[0]["configurable"]["integration_ids"] == ["gmail"]
        # The comms turn's own bag is left as it was: its next hand-off may need another app.
        assert "integration_ids" not in config["configurable"]

    async def test_an_attempt_that_only_reports_finished_work_starts_no_more_work(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        config = await turn_config()
        step = config["configurable"]["conversation_step"]
        config["configurable"]["conversation_step"] = {**step, "asked": False}
        mock_log = MagicMock()
        monkeypatch.setattr(executor_tool, "log", mock_log)
        response = await call_executor_with(config=config, task="check my Gmail inbox")
        await drain_background_tasks()

        assert response == NOTHING_NEW_ASKED
        mock_log.warning.assert_called_once_with(
            f"{LogTag.TOOL} call_executor refused: the attempt only reports finished work",
            conversation_id=CONVERSATION_ID,
        )
        assert spawned_runs == []
        assert await fake_redis.get(LOCK_KEY) is None
        assert (await runtime_ports().log.state(CONVERSATION_ID, "user-1")).work == ()

    async def test_the_handed_messages_become_the_works_answers_and_close_as_handed(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        open_ledger("run-1", {1: "m-handed"})
        try:
            await call_executor_with(
                config=await turn_config(comms_run="run-1"), task="x", for_messages=[1]
            )
            await drain_background_tasks()

            step = spawned_runs[0]["configurable"]["conversation_step"]
            assert step["answers"] == ["m-handed"]
            assert drain("run-1") == [Closure(how=Closing.HANDED, seqs=(1,))]
        finally:
            close_ledger("run-1")

    @pytest.mark.regression
    async def test_handing_a_message_not_open_answers_the_model_instead_of_raising(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        """Sentry GAIA-BACKEND-48D: the refusal left the tool as an exception, and every one became a Sentry error."""
        open_ledger("run-1", {1: "m-handed"})
        call = ToolCall(
            name=call_executor.name,
            id="call_1",
            type="tool_call",
            args={
                "task": "x",
                "for_messages": [9],
                "acceptance_criteria": [],
                "desired_outcome": DEFAULT_TEST_INTENT.desired_outcome,
                "time_horizon": DEFAULT_TEST_INTENT.time_horizon,
                "ack": "On it.",
                "integration_ids": [],
            },
        )
        try:
            result = await call_executor.ainvoke(call, config=await turn_config(comms_run="run-1"))

            assert isinstance(result, ToolMessage)
            assert result.status == "error"
            assert result.content == (
                "name messages still open in this conversation (open now: #1); not open: #9"
            )
            assert spawned_runs == []
            assert drain("run-1") == []
        finally:
            close_ledger("run-1")

    async def test_a_dispatch_the_log_refuses_closes_nothing(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(executor_tool, "record_work_started", AsyncMock(return_value=False))
        open_ledger("run-1", {1: "m-handed"})
        try:
            await call_executor_with(
                config=await turn_config(comms_run="run-1"), task="x", for_messages=[1]
            )

            assert spawned_runs == []
            assert drain("run-1") == []
        finally:
            close_ledger("run-1")

    async def test_the_work_names_the_comms_call_that_handed_it(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        await call_executor_with(config=await turn_config(), task="x", tool_call_id="call_7")

        (started,) = await logged(WorkStarted)
        assert started.handoff == "call_7"

    async def test_a_dispatch_without_a_user_refuses_loudly(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        config = await turn_config()
        del config["configurable"]["user_id"]

        with pytest.raises(RunUserMissingError):
            await call_executor_with(config=config, task="x")
        assert spawned_runs == []

    async def test_a_dispatch_with_no_stream_carries_an_empty_stream_id(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        """A run with no live client still gets a run identity."""
        await call_executor_with(config=await turn_config(stream_id=None), task="check my calendar")
        await drain_background_tasks()

        assert spawned_runs[0]["run"].stream_id == ""

    async def test_holds_the_busy_lock_with_its_own_value_and_a_ttl(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        response = await call_executor_with(config=await turn_config(), task="x")

        assert await fake_redis.get(LOCK_KEY) == f"stream-1:{task_id_from(response)}"
        # No TTL would wedge the conversation forever if the worker died mid-run.
        assert await fake_redis.ttl(LOCK_KEY) == EXECUTOR_BUSY_TTL

    async def test_background_task_is_kept_alive_then_released(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        # The registry is process-global — other test files in the same
        # worker may leave entries behind. Assert the DELTA, not an
        # absolute count, so the check is order-independent.
        baseline = set(background_tasks._background_tasks)
        await call_executor_with(config=await turn_config(), task="x")
        assert (
            len(background_tasks._background_tasks) == len(baseline) + 1
        )  # GC protection while in flight

        await drain_background_tasks()
        assert background_tasks._background_tasks == baseline

    async def test_active_todo_binding_reaches_the_executor_without_mutating_comms_config(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        config = await turn_config()
        await call_executor_with(config=config, task="continue todo", active_todo_id="todo-9")
        await drain_background_tasks()

        assert spawned_runs[0]["configurable"]["active_todo_id"] == "todo-9"
        assert "active_todo_id" not in config["configurable"]

    async def test_without_active_todo_no_binding_is_injected(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        await call_executor_with(config=await turn_config(), task="generic")
        await drain_background_tasks()

        assert "active_todo_id" not in spawned_runs[0]["configurable"]

    async def test_missing_thread_id_refuses_instead_of_running_unanchored(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        response = await call_executor_with(config=RunnableConfig(configurable={}), task="x")

        assert response == "Error: conversation context unavailable. Please try again."
        assert spawned_runs == []
        assert await fake_redis.keys(f"{EXECUTOR_BUSY_PREFIX}*") == []

    async def test_each_conversation_has_its_own_lock(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        await call_executor_with(config=await turn_config(), task="a")
        other = await turn_config("stream-2", conversation_id="conv-2")

        response = await call_executor_with(config=other, task="b")

        assert response.startswith("Handed to the executor")
        await drain_background_tasks()
        assert len(spawned_runs) == 2
        assert await fake_redis.get(f"{EXECUTOR_BUSY_PREFIX}conv-2") is not None


# ── call_executor: lock contention ───────────────────────────────────


class TestCallExecutorLockContention:
    async def test_second_call_in_the_same_turn_is_rejected_not_queued(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        """Queuing a same-turn duplicate ran deep research twice for one message."""
        first = await call_executor_with(config=await turn_config(), task="research")
        lock_before = await fake_redis.get(LOCK_KEY)

        second = await call_executor_with(config=await turn_config(), task="research")
        await drain_background_tasks()

        assert second == (
            "That task is already running from this same message, not "
            "starting it again. The results are on the way."
        )
        assert first.startswith("Handed to the executor")
        assert await redis_cache.client.llen(INBOX_KEY) == 0
        assert await fake_redis.get(LOCK_KEY) == lock_before
        assert len(spawned_runs) == 1

    async def test_a_different_turn_is_handed_to_the_run_already_going(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        fast_redirect: None,
    ) -> None:
        """Work asked for mid-run becomes a message inside that run, not a second run."""
        await call_executor_with(config=await turn_config("stream-1"), task="first")

        response = await call_executor_with(
            config=await turn_config("stream-2"),
            task="second",
            acceptance_criteria=["the draft is saved"],
            active_todo_id="todo-3",
        )
        await drain_background_tasks()

        handed_over = (
            "It's been added to the work already in progress and will be "
            "covered in the same answer. Acknowledge it with a reaction or a few plain "
            "words; never mention runs, task ids, queues, or waiting."
        )
        assert response == handed_over
        assert len(spawned_runs) == 1  # handed-over work must NOT start its own run
        entries = await inbox().read()
        handed_id = entries[0].id
        # The entry is keyed by this dispatch's own task id, what a selective cancel matches.
        assert UUID(handed_id).version == 4
        assert entries == [
            InboxEntry(
                id=handed_id,
                text=compose_executor_brief(
                    "second", ["the draft is saved"], intent=DEFAULT_TEST_INTENT
                ),
                tag=AgentTag.USER_INTERJECTION,
            )
        ]
        assert await fake_redis.ttl(INBOX_KEY) == EXECUTOR_INBOX_TTL

    async def test_the_handover_never_promises_a_separate_later_run(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        fast_redirect: None,
    ) -> None:
        """Comms speaks this string to the user."""
        await call_executor_with(config=await turn_config("stream-1"), task="first")

        response = await call_executor_with(config=await turn_config("stream-2"), task="second")

        assert "same answer" in response
        for broken_promise in ("queued", "right after", "next", "later"):
            assert broken_promise not in response.lower()

    async def test_holder_without_a_stream_id_is_never_waited_on(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        redirect_budget: list[float],
    ) -> None:
        """No stream id means no cancel can be observed — hand it over immediately."""
        await hold_lock(fake_redis, ":held-task")

        response = await call_executor_with(config=await turn_config("stream-2"), task="b")

        assert response.startswith("It's been added to the work already in progress")
        assert redirect_budget == []  # handed over immediately: the loop never polled
        assert await fake_redis.llen(INBOX_KEY) == 1

    @pytest.mark.parametrize(
        ("handed", "told"),
        [(["gmail", "todos"], "\n\nIntegrations it needs: gmail, todos"), (None, "")],
        ids=["told what it needs", "handed nothing"],
    )
    async def test_a_run_already_under_way_is_told_the_integrations_a_new_task_needs(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        handed: list[str] | None,
        told: str,
    ) -> None:
        """Its opening step is past, so nothing else would name them."""
        await hold_lock(fake_redis, ":held-task")

        await call_executor_with(
            config=await turn_config("stream-2"), task="b", integration_ids=handed
        )

        (entry,) = await inbox().read()
        assert entry.text == compose_executor_brief("b", [], intent=DEFAULT_TEST_INTENT) + told

    @pytest.mark.regression
    async def test_a_lock_whose_run_died_is_reclaimed_and_the_request_runs_live(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        """A holder that died with its process never drains the inbox: handing a retry to it lost the retry for the lock's whole TTL."""
        age = EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS + 5
        await fake_redis.set(LOCK_KEY, "dead-stream:dead-task", ex=EXECUTOR_BUSY_TTL - age)

        response = await call_executor_with(config=await turn_config("stream-2"), task="retry")
        await drain_background_tasks()

        assert response.startswith("Handed to the executor")
        assert len(spawned_runs) == 1
        assert await redis_cache.client.llen(INBOX_KEY) == 0
        assert (await fake_redis.get(LOCK_KEY) or "").startswith("stream-2:")

    # ── call_executor: same-turn redirect ("stop X, do Y") ───────────────

    async def test_a_lock_retaken_between_read_and_retry_waits_on_and_joins_no_holder(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        redirect_budget: list[float],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Freed by a cancel and taken by another dispatch before the retry: no holder is known."""
        monkeypatch.setattr(executor_tool, "claim_conversation", AsyncMock(return_value=False))
        monkeypatch.setattr(executor_tool, "try_acquire_lock", AsyncMock(return_value=False))
        record = AsyncMock(wraps=record_work_started)
        monkeypatch.setattr(executor_tool, "record_work_started", record)

        await call_executor_with(config=await turn_config(), task="x")

        assert redirect_budget == []
        assert record.await_args is not None
        assert record.await_args.kwargs["joins"] == ""
        assert spawned_runs == []
        assert await inbox().read() == []


class TestRedirectAcquire:
    async def test_redirect_runs_live_when_the_cancel_frees_the_lock(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        fast_redirect: None,
        release_lock_on_attempt: Callable[[int], None],
    ) -> None:
        await fake_redis.set(LOCK_KEY, "old-stream:old-task", ex=EXECUTOR_BUSY_TTL)
        await request_stop("old-stream")

        # Release on the 14th acquire attempt (1 pre-redirect + 13 redirect
        # polls, waited=0.12): past DETECT (0.1), inside WAIT (0.5) — the
        # observed cancel must keep the loop polling past the detect window.
        release_lock_on_attempt(14)
        response = await call_executor_with(config=await turn_config("new-stream"), task="do Y")
        await drain_background_tasks()

        assert response.startswith("Handed to the executor")
        assert await redis_cache.client.llen(INBOX_KEY) == 0
        assert len(spawned_runs) == 1
        assert await fake_redis.get(LOCK_KEY) == f"new-stream:{task_id_from(response)}"

    async def test_lock_freed_without_a_cancel_signal_is_still_taken_live(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        fast_redirect: None,
        release_lock_on_attempt: Callable[[int], None],
    ) -> None:
        """Cancel_executor drops the busy key without cancel_stream for blank stream ids, so is_cancelled may never flip — acquisition must not be gated on it."""
        await fake_redis.set(LOCK_KEY, "old-stream:old-task", ex=EXECUTOR_BUSY_TTL)

        # Release on the 3rd acquire attempt (2nd redirect poll, waited=0.01 —
        # inside DETECT=0.1): no cancel signal ever flips, yet the free lock
        # must still be taken.
        release_lock_on_attempt(3)
        response = await call_executor_with(config=await turn_config("new-stream"), task="do Y")
        await drain_background_tasks()

        assert response.startswith("Handed to the executor")
        assert len(spawned_runs) == 1

    async def test_gives_up_at_the_detect_window_when_no_cancel_is_in_flight(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        fast_redirect: None,
        redirect_budget: list[float],
    ) -> None:
        """A genuinely busy other turn is handed over fast, not waited on for WAIT_S."""
        await hold_lock(fake_redis, "old-stream:old-task")

        response = await call_executor_with(config=await turn_config("new-stream"), task="do Y")

        assert response.startswith("It's been added to the work already in progress")
        # DETECT (0.1) reached, WAIT (0.5) not.
        assert 0.1 <= sum(redirect_budget) < 0.4
        assert await fake_redis.llen(INBOX_KEY) == 1

    async def test_hands_over_after_the_full_wait_when_the_cancel_never_lands(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        fast_redirect: None,
        redirect_budget: list[float],
    ) -> None:
        await hold_lock(fake_redis, "old-stream:old-task")
        await request_stop("old-stream")

        response = await call_executor_with(config=await turn_config("new-stream"), task="do Y")

        assert response.startswith("It's been added to the work already in progress")
        assert sum(redirect_budget) >= 0.5  # the full budget, because a cancel was seen
        assert await fake_redis.llen(INBOX_KEY) == 1
        assert spawned_runs == []

    async def test_cancel_and_call_in_one_turn_stream_into_the_same_turn(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        broadcast: AsyncMock,
    ) -> None:
        """The headline case: the tool node runs both tool calls concurrently."""
        await fake_redis.set(LOCK_KEY, "old-stream:old-task", ex=EXECUTOR_BUSY_TTL)
        config = await stopping(running="old-task", stream_id="new-stream")

        cancel_response, call_response = await asyncio.gather(
            run_cancel_executor(config=config, task_ids=[]),
            call_executor_with(config=config, task="do Y instead"),
        )
        await drain_background_tasks()

        assert cancel_response == "Cancelled: old-task."
        assert call_response.startswith("Handed to the executor")
        assert len(spawned_runs) == 1
        # Ran live in this turn, so nothing of "do Y instead" was handed over —
        # the only thing left for the executor is the stop notice.
        assert [entry.tag for entry in await inbox().read()] == [AgentTag.EXECUTOR_INTERRUPTED]


# ── call_executor: failure handling ──────────────────────────────────


class TestCallExecutorFailures:
    async def test_failure_after_acquiring_releases_this_dispatch_lock(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def explode(stream_id: str) -> None:
            raise RuntimeError("session registry down")

        monkeypatch.setattr(executor_tool, "mark_executor_spawned", explode)

        response = await call_executor_with(config=await turn_config(), task="x")

        assert response == "Error: starting task failed: session registry down"
        assert await fake_redis.get(LOCK_KEY) is None
        assert spawned_runs == []

    async def test_failure_in_the_handover_branch_never_frees_a_foreign_lock(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        fast_redirect: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An unconditional release here let a second executor run concurrently."""
        await hold_lock(fake_redis, "stream-1:live-task")

        async def explode(*args: Any, **kwargs: Any) -> InboxEntry:
            raise RuntimeError("redis write failed")

        monkeypatch.setattr(ExecutorInbox, "append", explode)

        response = await call_executor_with(config=await turn_config("stream-2"), task="b")

        assert response == "Error: starting task failed: redis write failed"
        assert await fake_redis.get(LOCK_KEY) == "stream-1:live-task"


# ── cancel_executor with nothing running ─────────────────────────────


class TestCancelExecutorWithNothingRunning:
    async def test_a_stop_with_nothing_running_anywhere_still_reports_nothing(
        self, fake_redis: AsyncRedisCommands
    ) -> None:
        response = await run_cancel_executor(config=await stopping(), task_ids=[])

        assert response == "No executor tasks are running or pending for this conversation."


# ── cancel_executor ──────────────────────────────────────────────────


class TestCancelExecutor:
    async def test_without_a_conversation_there_is_nothing_to_cancel(
        self, fake_redis: AsyncRedisCommands
    ) -> None:
        assert (
            await run_cancel_executor(config=RunnableConfig(configurable={}), task_ids=[])
            == "No conversation context available."
        )

    async def test_reports_when_nothing_is_running_or_pending(
        self, fake_redis: AsyncRedisCommands
    ) -> None:
        response = await run_cancel_executor(config=await stopping(), task_ids=[])

        assert response == "No executor tasks are running or pending for this conversation."

    async def test_empty_task_ids_cancels_the_run_and_the_whole_inbox(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        cancelled_streams: list[tuple[str, StopBy | None]] = []
        monkeypatch.setattr(
            running_registry,
            "request_stop",
            AsyncMock(
                side_effect=lambda stream_id, by=None: cancelled_streams.append((stream_id, by))
            ),
        )
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)
        await inbox().append("c75de8c1b7c3ae5252091267", "first thing")
        await inbox().append("q2", "second thing")

        response = await run_cancel_executor(
            config=await stopping("c75de8c1b7c3ae5252091267", "q2"), task_ids=[]
        )

        assert response == "Cancelled: running-task, c75de8c1b7c3ae5252091267, q2."
        # Comms stopped it, not the user: its report must not say the user did.
        assert cancelled_streams == [("stream-1", StopBy.GAIA)]
        assert await fake_redis.get(LOCK_KEY) is None
        # Everything the user asked for is gone; only the stop notice for the
        # next run survives the clear.
        assert [entry.tag for entry in await inbox().read()] == [AgentTag.EXECUTOR_INTERRUPTED]

    async def test_cancelling_only_the_running_task(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)

        response = await run_cancel_executor(config=config_for(), task_ids=["running-task"])

        assert response == "Cancelled: running-task."
        assert await fake_redis.get(LOCK_KEY) is None

    async def test_cancelling_the_running_task_leaves_the_browser_another_task_left_waiting(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """B1: the tool names one task, so it is no full Stop: a browser another task drove stays."""
        ended = AsyncMock(return_value=True)
        monkeypatch.setattr(work_cancel, "end_browser", ended)
        waiting = browser_record(user_id="u1")
        waiting.task_id = "waiting-task"
        await save_record(CONVERSATION_ID, waiting)
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)

        await run_cancel_executor(config=config_for(), task_ids=["running-task"])

        ended.assert_not_awaited()

    async def test_cancelling_a_pending_entry_leaves_the_running_one_alone(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        cancel_stream = AsyncMock()
        monkeypatch.setattr(running_registry, "request_stop", cancel_stream)
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)
        await inbox().append("q2", "kill")

        response = await run_cancel_executor(config=config_for(), task_ids=["q2"])

        assert response == (
            "Cancelled: q2. Currently running task was not in the cancel list, still running."
        )
        assert await fake_redis.get(LOCK_KEY) == "stream-1:running-task"
        cancel_stream.assert_not_awaited()

    async def test_selective_cancel_removes_only_the_named_pending_entries(
        self, fake_redis: AsyncRedisCommands, broadcast: AsyncMock
    ) -> None:
        """Cancelling "the second thing I asked for" must not take the rest with it."""
        await inbox().append("c75de8c1b7c3ae5252091267", "keep this")
        await inbox().append("q2", "kill this")
        await inbox().append("q3", "keep this too")

        response = await run_cancel_executor(config=config_for(), task_ids=["q2"])

        assert response == "Cancelled: q2."
        assert [(entry.id, entry.text) for entry in await inbox().read()] == [
            ("c75de8c1b7c3ae5252091267", "keep this"),
            ("q3", "keep this too"),
        ]
        assert await fake_redis.ttl(INBOX_KEY) == EXECUTOR_INBOX_TTL

    async def test_removing_the_last_pending_entry_drops_the_inbox_key(
        self, fake_redis: AsyncRedisCommands, broadcast: AsyncMock
    ) -> None:
        await inbox().append("c75de8c1b7c3ae5252091267", "only thing")

        response = await run_cancel_executor(
            config=config_for(), task_ids=["c75de8c1b7c3ae5252091267"]
        )

        assert response == "Cancelled: c75de8c1b7c3ae5252091267."
        assert await fake_redis.exists(INBOX_KEY) == 0

    async def test_pending_only_cancel_all_when_no_run_holds_the_lock(
        self, fake_redis: AsyncRedisCommands, broadcast: AsyncMock
    ) -> None:
        await inbox().append("c75de8c1b7c3ae5252091267", "pending work")

        response = await run_cancel_executor(
            config=await stopping("c75de8c1b7c3ae5252091267"), task_ids=[]
        )

        assert response == "Cancelled: c75de8c1b7c3ae5252091267."

    async def test_unmatched_task_ids_change_nothing(
        self, fake_redis: AsyncRedisCommands, broadcast: AsyncMock
    ) -> None:
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)
        await inbox().append("c75de8c1b7c3ae5252091267", "pending work")

        response = await run_cancel_executor(config=config_for(), task_ids=["unknown"])

        assert response == "None of the specified task_ids matched any running or pending tasks."
        assert await fake_redis.get(LOCK_KEY) == "stream-1:running-task"
        assert [entry.id for entry in await inbox().read()] == ["c75de8c1b7c3ae5252091267"]
        broadcast.assert_not_awaited()

    @pytest.mark.parametrize("blank_stream_id", ["", "1"])
    async def test_placeholder_stream_ids_are_not_cancelled_as_streams(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
        blank_stream_id: str,
    ) -> None:
        cancel_stream = AsyncMock()
        monkeypatch.setattr(running_registry, "request_stop", cancel_stream)
        await fake_redis.set(LOCK_KEY, f"{blank_stream_id}:held-task", ex=EXECUTOR_BUSY_TTL)

        response = await run_cancel_executor(
            config=await stopping(running="held-task"), task_ids=[]
        )

        assert response == "Cancelled: held-task."
        cancel_stream.assert_not_awaited()
        assert await fake_redis.get(LOCK_KEY) is None

    async def test_a_lock_no_logged_task_holds_is_not_the_stops_to_cancel(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await fake_redis.set(LOCK_KEY, "bare-stream-id", ex=EXECUTOR_BUSY_TTL)

        response = await run_cancel_executor(config=await stopping(), task_ids=[])

        assert response == "No executor tasks are running or pending for this conversation."
        assert await fake_redis.get(LOCK_KEY) == "bare-stream-id"

    async def test_a_failed_cancel_leaves_the_running_task_lock_intact(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Freeing the lock of a run we failed to stop allows two live executors."""
        monkeypatch.setattr(
            running_registry,
            "request_stop",
            AsyncMock(side_effect=RuntimeError("redis connection reset")),
        )
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)

        response = await run_cancel_executor(config=await stopping(), task_ids=[])

        assert response == "Cancellation attempted but hit an error: redis connection reset"
        assert await fake_redis.get(LOCK_KEY) == "stream-1:running-task"
        broadcast.assert_not_awaited()


class TestCancelEverythingIsTheConversationStop:
    """cancel_executor([]) is a logged Stop like the Stop button's, covering what came before the attempt."""

    async def test_stop_everything_cancels_run_its_hand_overs_approvals_and_subagents(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        closed_ledger_approvals: AsyncMock,
    ) -> None:
        await seed_live_work(CONVERSATION_ID)

        response = await run_cancel_executor(
            config=await stopping(
                "queued-task",
                approvals=["approval-1"],
                detached=[SUBAGENT_STREAM],
            ),
            task_ids=[],
        )

        assert response == "Cancelled: running-task, queued-task, 1 running subagent(s)."
        assert await stop_requested(EXECUTOR_STREAM)
        assert await stop_requested(SUBAGENT_STREAM)
        assert await fake_redis.get(LOCK_KEY) is None
        closed_ledger_approvals.assert_awaited_once_with(CONVERSATION_ID, "user-1", ("approval-1",))

    async def test_the_models_stop_is_not_the_users_and_emits_no_event(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        posthog_events: list[dict[str, object]],
    ) -> None:
        await seed_live_work(CONVERSATION_ID)

        await run_cancel_executor(config=await stopping(), task_ids=[])

        assert posthog_events == []

    async def test_stop_everything_closes_approvals_when_no_run_holds_the_lock(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        closed_ledger_approvals: AsyncMock,
    ) -> None:
        """A parked approval outlives the busy lock; left open, Approve revives the stopped work."""
        closed_ledger_approvals.return_value = ["approval-1"]

        response = await run_cancel_executor(
            config=await stopping(approvals=["approval-1"]), task_ids=[]
        )

        assert response == "Cancelled: 1 pending approval(s)."
        closed_ledger_approvals.assert_awaited_once_with(CONVERSATION_ID, "user-1", ("approval-1",))


class TestStoppingWorkOutsideThisChat:
    """GAIA-691: "stop that workflow" from another chat; the workflow runs in a conversation of its own."""

    @pytest.fixture(autouse=True)
    def stops_counted(self, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
        """Take the stop events: this suite's user id is not one analytics accepts."""
        capture = MagicMock()
        monkeypatch.setattr(conversation_stop_service, "UserId", str)
        monkeypatch.setattr(conversation_stop_service, "capture", capture)
        return capture

    @staticmethod
    async def _run_in(conversation_id: str, name: str, *, hour: int = 8) -> RunningWork:
        """Log live work in another conversation, as a fire of name caused it."""
        ports = runtime_ports()
        cause = f"cause-{conversation_id}"
        await accept(ports, conversation_id, "user-1", user(cause))
        assert await record_work_carried(conversation_id, "user-1", f"task-{conversation_id}")
        return RunningWork(
            id=cause,
            conversation_id=conversation_id,
            name=name,
            started_at=datetime(2026, 1, 5, hour, tzinfo=UTC),
            awaits_approval=False,
        )

    @staticmethod
    async def _live(conversation_id: str) -> list[str]:
        state = await runtime_ports().log.state(conversation_id, "user-1")
        return [work.task_id for work in state.work]

    async def test_naming_it_stops_that_conversation_and_leaves_every_other_running(
        self,
        fake_redis: AsyncRedisCommands,
        elsewhere: list[RunningWork],
        stops_counted: MagicMock,
    ) -> None:
        digest = await self._run_in("c-digest", 'workflow "Morning digest"')
        triage = await self._run_in("c-triage", 'workflow "Inbox triage"')
        elsewhere += [digest, triage]
        config = await stopping()

        response = await run_cancel_executor(config=config, task_ids=[digest.id])

        assert response.startswith('Stopped outside this chat: workflow "Morning digest".')
        assert await self._live("c-digest") == []
        assert await self._live("c-triage") == ["task-c-triage"]
        # Naming only outside work is never the empty list that stops everything here.
        assert await self._live(CONVERSATION_ID) == ["running-task"]
        assert await logged(StopRequested) == []
        stops_counted.assert_called_once()

    async def test_ids_of_both_places_stop_both(
        self, fake_redis: AsyncRedisCommands, elsewhere: list[RunningWork]
    ) -> None:
        elsewhere.append(await self._run_in("c-digest", 'workflow "Morning digest"'))
        await inbox().append("q2", "kill this")

        response = await run_cancel_executor(config=config_for(), task_ids=["cause-c-digest", "q2"])

        assert response.startswith('Stopped outside this chat: workflow "Morning digest".')
        assert response.endswith("Cancelled: q2.")
        assert await self._live("c-digest") == []

    async def test_stopping_several_with_a_new_instruction_reports_all_of_it(
        self, fake_redis: AsyncRedisCommands, elsewhere: list[RunningWork]
    ) -> None:
        elsewhere.append(await self._run_in("c-digest", 'workflow "Morning digest"'))
        elsewhere.append(await self._run_in("c-watch", 'to-do "Watch the deploy"'))

        response = await run_cancel_executor(
            config=config_for(),
            task_ids=["cause-c-digest", "cause-c-watch"],
            message="check gmail instead",
        )

        assert response == (
            'Stopped outside this chat: workflow "Morning digest", to-do "Watch the deploy". '
            "Only what was running stopped; whatever starts it again (a schedule, a trigger, a next "
            "check) is unchanged. The new instruction was not started: hand it to call_executor."
        )
        assert await self._live("c-digest") == await self._live("c-watch") == []

    @pytest.mark.parametrize("task_ids", [[], ["finished-since"]], ids=["all", "unknown-id"])
    async def test_with_nothing_to_stop_here_it_says_what_runs_elsewhere(
        self,
        fake_redis: AsyncRedisCommands,
        elsewhere: list[RunningWork],
        task_ids: list[str],
    ) -> None:
        elsewhere.append(await self._run_in("c-digest", 'workflow "Morning digest"'))
        config = await turn_config(user_timezone="+05:30")

        response = await run_cancel_executor(config=config, task_ids=task_ids)

        assert (
            'id=cause-c-digest | workflow "Morning digest" | started Mon 5 Jan 1:30 pm' in response
        )
        assert await self._live("c-digest") == ["task-c-digest"]

    async def test_an_outside_apps_turn_neither_stops_nor_learns_of_it(
        self, fake_redis: AsyncRedisCommands, elsewhere: list[RunningWork]
    ) -> None:
        elsewhere.append(await self._run_in("c-digest", 'workflow "Morning digest"'))

        response = await run_cancel_executor(
            config=config_for(connected_app_grant_id="grant-1"), task_ids=["cause-c-digest"]
        )

        assert response == "None of the specified task_ids matched any running or pending tasks."
        assert await self._live("c-digest") == ["task-c-digest"]


class TestCancelClosesHilApprovals:
    """A parked run's approval card is a live way back into the run.

    The record outlives both the busy lock and the stream cancel flag, and a resume
    runs under a fresh stream id the cancel never covered — so a still-pending
    approval re-dispatches exactly the run the user asked to stop.
    """

    async def test_stopping_the_running_task_closes_its_pending_approvals(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        closed_ledger_approvals: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)

        await run_cancel_executor(config=await stopping(approvals=["approval-1"]), task_ids=[])

        closed_ledger_approvals.assert_awaited_once_with(CONVERSATION_ID, "user-1", ("approval-1",))

    async def test_stopping_the_running_task_closes_ledger_approvals_too(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        closed_ledger_approvals: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Ledger PENDING rows outlive the run exactly like barrier records: a
        # later Approve must not re-animate work the user stopped.
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)

        await run_cancel_executor(config=await stopping(approvals=["ledger-1"]), task_ids=[])

        closed_ledger_approvals.assert_awaited_once_with(CONVERSATION_ID, "user-1", ("ledger-1",))

    async def test_naming_the_running_task_closes_its_pending_approvals(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        closed_ledger_approvals: AsyncMock,
    ) -> None:
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)

        await run_cancel_executor(
            config=await stopping(approvals=["approval-1"]), task_ids=["running-task"]
        )

        closed_ledger_approvals.assert_awaited_once_with(CONVERSATION_ID, "user-1", ["approval-1"])

    async def test_sparing_the_running_task_leaves_its_approvals_alone(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        closed_ledger_approvals: AsyncMock,
    ) -> None:
        # Only pending work is cancelled; the parked run is still waiting on its
        # approval, so closing it would break a task the user never stopped.
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)
        await inbox().append("c75de8c1b7c3ae5252091267", "pending work")

        await run_cancel_executor(config=config_for(), task_ids=["c75de8c1b7c3ae5252091267"])

        closed_ledger_approvals.assert_not_awaited()

    async def test_nothing_matched_closes_nothing(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        closed_ledger_approvals: AsyncMock,
    ) -> None:
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)

        await run_cancel_executor(config=config_for(), task_ids=["unknown"])

        closed_ledger_approvals.assert_not_awaited()

    async def test_a_failure_closing_approvals_surfaces_and_keeps_the_lock(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        closed_ledger_approvals: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Reporting a clean cancel while approvals stayed pending would leave the
        # user believing a stopped action can no longer run.
        closed_ledger_approvals.side_effect = RuntimeError("database unavailable")
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)

        response = await run_cancel_executor(
            config=await stopping(approvals=["approval-1"]), task_ids=[]
        )

        assert response == "Cancellation attempted but hit an error: database unavailable"
        broadcast.assert_not_awaited()


class TestCancelAnnouncesTheInterruption:
    """The executor's thread is per-conversation and outlives the run it stopped.

    A cancelled task therefore sits in that history as unfinished business, and
    the next run picks up exactly what the user just stopped unless the stop is
    committed into the same thread. A redirect rides along with it, so "stop
    that, do X" reaches the executor as one thing and cannot be resumed in
    between.
    """

    async def test_a_redirect_reaches_the_next_run_with_the_stop(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)

        await run_cancel_executor(
            config=await stopping(), task_ids=[], message="book the 4pm slot instead"
        )

        notice, redirect = await inbox().read()
        assert notice.tag == AgentTag.EXECUTOR_INTERRUPTED
        assert "INTERRUPTED by the user" in notice.text
        # The redirect is its own entry, not folded into the notice: a stop
        # notice must never look like pending work, or finalize starts a run
        # for it (a bare Stop then spawned a run whose task WAS the notice).
        assert redirect.tag == AgentTag.USER_INTERJECTION
        assert redirect.text == "book the 4pm slot instead"
        UUID(redirect.id)

    async def test_a_redirect_with_a_named_task_reaches_the_next_run_with_the_stop(
        self, fake_redis: AsyncRedisCommands, broadcast: AsyncMock
    ) -> None:
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)

        await run_cancel_executor(
            config=await stopping(), task_ids=["running-task"], message="do the 4pm instead"
        )

        notice, redirect = await inbox().read()
        assert notice.tag == AgentTag.EXECUTOR_INTERRUPTED
        assert redirect.tag == AgentTag.USER_INTERJECTION
        assert redirect.text == "do the 4pm instead"

    async def test_each_stop_is_logged_under_its_own_id(
        self, fake_redis: AsyncRedisCommands, broadcast: AsyncMock
    ) -> None:
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)

        await run_cancel_executor(config=await stopping(), task_ids=[])

        (stop,) = await logged(StopRequested)
        assert re.fullmatch(r"stop:[0-9a-f]{32}", stop.id)

    async def test_a_plain_stop_announces_the_interruption_without_a_redirect(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)

        await run_cancel_executor(config=await stopping(), task_ids=[])

        entries = await inbox().read()
        assert len(entries) == 1
        assert entries[0].tag == AgentTag.EXECUTOR_INTERRUPTED
        assert "What the user wants instead" not in entries[0].text

    async def test_cancelling_pending_work_alone_announces_nothing(
        self, fake_redis: AsyncRedisCommands, broadcast: AsyncMock
    ) -> None:
        """No run was stopped, so there is no interruption to report."""
        await inbox().append("c75de8c1b7c3ae5252091267", "drop this")

        response = await run_cancel_executor(
            config=config_for(), task_ids=["c75de8c1b7c3ae5252091267"]
        )

        assert response == "Cancelled: c75de8c1b7c3ae5252091267."
        assert await inbox().read() == []


class TestCancelStopsSubagents:
    """A background subagent outlives the executor run that dispatched it."""

    @staticmethod
    async def _running(subagent_id: str, dispatched_by: str) -> str:
        stream_id = f"subagent_{subagent_id}"
        claimed = await RunningSubagents(CONVERSATION_ID).claim(
            RunningSubagent(
                subagent_id=subagent_id,
                subagent_thread_id=f"spawn_{CONVERSATION_ID}_{subagent_id}",
                integration_id="ticker",
                agent_name="ticker_agent",
                task_summary="tick",
                started_at="2026-09-25T00:00:00Z",
                stream_id=stream_id,
                dispatched_by=dispatched_by,
            )
        )
        assert claimed
        return stream_id

    @pytest.mark.regression
    async def test_stop_everything_reaches_a_subagent_whose_executor_run_already_finished(
        self, fake_redis: AsyncRedisCommands, broadcast: AsyncMock
    ) -> None:
        stream_id = await self._running("s1", dispatched_by="finished-turn")

        response = await run_cancel_executor(
            config=await stopping(detached=[stream_id]), task_ids=[]
        )

        assert response == "Cancelled: 1 running subagent(s)."
        assert await stop_requested(stream_id)
        assert [e.tag for e in await inbox().read()] == [AgentTag.EXECUTOR_INTERRUPTED]

    @pytest.mark.regression
    async def test_stopping_the_running_task_stops_only_the_subagents_it_dispatched(
        self, fake_redis: AsyncRedisCommands, broadcast: AsyncMock
    ) -> None:
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)
        mine = await self._running("mine", dispatched_by="stream-1")
        theirs = await self._running("theirs", dispatched_by="earlier-turn")

        response = await run_cancel_executor(config=config_for(), task_ids=["running-task"])

        assert response == "Cancelled: running-task, 1 running subagent(s)."
        assert await stop_requested(mine)
        assert not await stop_requested(theirs)

    async def test_cancelling_pending_work_leaves_running_subagents_alone(
        self, fake_redis: AsyncRedisCommands, broadcast: AsyncMock
    ) -> None:
        stream_id = await self._running("s1", dispatched_by="finished-turn")
        await inbox().append("c75de8c1b7c3ae5252091267", "drop this")

        response = await run_cancel_executor(
            config=config_for(), task_ids=["c75de8c1b7c3ae5252091267"]
        )

        assert response == "Cancelled: c75de8c1b7c3ae5252091267."
        assert not await stop_requested(stream_id)


# ── malformed inbox entries ──────────────────────────────────────────


class TestMalformedInboxEntries:
    """One unreadable entry must not wedge the channel for the conversation.

    Nothing can be recovered from a value that will not parse, so _decode
    skips it — but skipping has to leave every readable entry beside it working,
    both for a drain and for the cancel that reaches pending work by id.
    """

    async def test_a_json_scalar_entry_does_not_abort_the_cancellation(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Json.loads("5") is an int; subscripting it raises a TypeError, which outside the decode guard aborted the cancel and destroyed the running task's lock."""
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)
        await redis_cache.client.rpush(INBOX_KEY, "5")
        await inbox().append("c75de8c1b7c3ae5252091267", "cancel me")

        response = await run_cancel_executor(
            config=config_for(), task_ids=["c75de8c1b7c3ae5252091267"]
        )

        assert response == (
            "Cancelled: c75de8c1b7c3ae5252091267. Currently running task was not in the cancel list, still running."
        )
        assert await fake_redis.get(LOCK_KEY) == "stream-1:running-task"
        # The unreadable entry is left exactly where it is, not silently rewritten
        # away, while the readable one beside it was reached and removed.
        assert (await redis_cache.client.lrange(INBOX_KEY, 0, -1))[0] == "5"
        assert "c75de8c1b7c3ae5252091267" not in [entry.id for entry in await inbox().read()]

    async def test_an_entry_without_an_id_is_never_matched(
        self, fake_redis: AsyncRedisCommands, broadcast: AsyncMock
    ) -> None:
        await redis_cache.client.rpush(INBOX_KEY, json.dumps({"text": "orphan"}))

        response = await run_cancel_executor(
            config=config_for(), task_ids=["c75de8c1b7c3ae5252091267"]
        )

        assert response == "None of the specified task_ids matched any running or pending tasks."
        assert await redis_cache.client.llen(INBOX_KEY) == 1


# ── cancel broadcast ─────────────────────────────────────────────────


# ── module surface ───────────────────────────────────────────────────


def test_a_stopped_run_without_a_task_id_is_reported_as_running() -> None:
    report = executor_tool._cancel_report(WorkCancelled(executor_stopped=True), targeted=False)
    assert report == "Cancelled: running."


def test_a_stop_that_closed_the_browser_says_so() -> None:
    report = executor_tool._cancel_report(WorkCancelled(browser_closed=True), targeted=False)
    assert report == "Cancelled: the browser."


def test_both_executor_tools_are_exported_for_the_comms_agent() -> None:
    assert [tool.name for tool in tools] == ["call_executor", "cancel_executor"]


@pytest.mark.unit
class TestDispatchThreadsTheTurnsIdentity:
    """What the comms turn hands the executor about *which* turn it is.

    bot_message_id is the original live turn's message: a HIL pause resumes
    onto it rather than minting a rival placeholder, so losing it here splits the
    turn in front of the user — the client renders a second bubble with its own
    tool accordion and the first one never finishes.
    """

    async def test_the_bot_message_id_reaches_the_executor_run(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        await call_executor_with(
            config=await turn_config(bot_message_id="bmsg-7"), task="check my calendar"
        )
        await drain_background_tasks()

        assert spawned_runs[0]["run"].bot_message_id == "bmsg-7"

    async def test_a_turn_without_one_dispatches_with_none(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        """Only a HIL pause sets it; a plain live turn must dispatch cleanly rather than carrying a stale id from the configurable."""
        await call_executor_with(config=await turn_config(), task="check my calendar")
        await drain_background_tasks()

        assert spawned_runs[0]["run"].bot_message_id is None

    async def test_the_users_own_wording_reaches_the_executor(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        """The executor's brief carries the verbatim request alongside comms' paraphrase, so a detail comms dropped is still recoverable downstream."""
        await call_executor_with(
            config=await turn_config(
                user_request="pls archive the junk mail and flag the offer thing"
            ),
            task="triage the inbox",
        )
        await drain_background_tasks()

        brief = spawned_runs[0]["task"]
        assert brief.startswith(
            "Original request (verbatim):\npls archive the junk mail and flag the offer thing"
        )
        assert "triage the inbox" in brief

    async def test_identifiers_survive_a_paraphrase_that_mangles_them(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        """Regression: a pasted billing table went to the executor with 3 of its 4 recipient addresses corrupted by the comms model's rewrite, and no verbatim copy to check against."""
        pasted = (
            "writetokhair@gmail.com\tFailed\t$30.00\tsub_0Ni7oWIA6kMF0ogWiKC3x\n"
            "tmunson750@gmail.com\tCancelled\t$30.00\tsub_0NfdUP7ekmLIw59KBtWwa"
        )
        await call_executor_with(
            config=await turn_config(user_request=pasted),
            task="email writetokhair@gmail.com and tmndo.send@gmail.com about sub_0Ni7cWqI5",
        )
        await drain_background_tasks()

        brief = spawned_runs[0]["task"]
        assert pasted in brief
        assert "sub_0NfdUP7ekmLIw59KBtWwa" in brief


FALLBACK_NOTE = (
    "<playbook_fallback>\n"
    "The playbook for this workflow was replayed first and it stopped partway.\n\n"
    "These steps ALREADY RAN in this same execution, and their effects are real:\n"
    "- events (list_events) -> 12 events\n\n"
    "Do not repeat them. Pick up from where the replay stopped and finish the workflow.\n"
    "</playbook_fallback>"
)


def _failed_playbook() -> PlaybookDocument:
    now = datetime.now(UTC)
    return PlaybookDocument(
        playbook_id="pb-1",
        workflow_id="wf-1",
        user_id="user-1",
        workflow_hash="h",
        description="d",
        steps=[ToolStep(id="events", tool="list_events", args={})],
        last_run_status=PlaybookRunStatus.FAILED,
        last_run_reason="stopped at step 2 (send_email)",
        created_at=now,
        updated_at=now,
    )


@pytest.mark.unit
class TestStoppedReplayRecordReachesTheExecutor:
    """A workflow fire whose replay stopped partway is finished by the executor.

    The replay's record used to reach only comms, as part of the trigger
    message, while the executor got the heal brief alone: "do the work properly
    yourself" with no word that half of it had already happened. The record now
    rides the configurable, like the verbatim request, and lands in the brief
    exactly as the worker wrote it.
    """

    async def test_the_fallback_note_reaches_the_brief_verbatim(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(executor_tool, "get_last_run_brief", AsyncMock(return_value=""))
        monkeypatch.setattr(
            playbook_repository, "get_for_workflow", AsyncMock(return_value=_failed_playbook())
        )

        await call_executor_with(
            config=await turn_config(workflow_id="wf-1", playbook_fallback=FALLBACK_NOTE),
            task="finish the agenda run",
        )
        await drain_background_tasks()

        brief = spawned_runs[0]["task"]
        assert FALLBACK_NOTE in brief
        assert "stopped at step 2 (send_email)" in brief, "still the heal brief"
        assert brief.index("finish the agenda run") < brief.index(FALLBACK_NOTE)

    async def test_a_resumed_fire_hands_the_executor_its_approved_step(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Regression: a workflow resumed after an approval never told its run the step was approved."""
        monkeypatch.setattr(executor_tool, "get_last_run_brief", AsyncMock(return_value=""))
        monkeypatch.setattr(playbook_repository, "get_for_workflow", AsyncMock(return_value=None))
        ticket = "APPROVAL_READY ap_1: the user approved Add the todo."

        await call_executor_with(
            config=await turn_config(workflow_id="wf-1", approval_ticket=ticket),
            task="run the workflow",
        )
        await drain_background_tasks()

        assert ticket in spawned_runs[0]["task"]

    async def test_a_fire_without_a_stopped_replay_carries_no_record(
        self,
        fake_redis: AsyncRedisCommands,
        spawned_runs: list[dict[str, Any]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(executor_tool, "get_last_run_brief", AsyncMock(return_value=""))
        monkeypatch.setattr(
            playbook_repository, "get_for_workflow", AsyncMock(return_value=_failed_playbook())
        )

        await call_executor_with(
            config=await turn_config(workflow_id="wf-1"), task="run the agenda"
        )
        await drain_background_tasks()

        assert "playbook_fallback" not in spawned_runs[0]["task"]


@pytest.mark.unit
class TestDispatchAcknowledgement:
    """Comms writes its user-facing reply from this string, before the executor has run a single tool.

    It is the one place where the wording *is* the behaviour: it must not read as completion, and
    it has to name the approval gate the user may be about to see. Asserted verbatim rather than by
    substring — a reworded clause that quietly drops "Nothing has run yet" or the approval sentence
    is exactly the regression that would ship a bot announcing work it has not done.
    """

    async def test_the_acknowledgement_is_exact(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        response = await call_executor_with(config=await turn_config(), task="send the email")
        task_id = task_id_from(response)

        assert response == (
            f"Handed to the executor (task_id: {task_id}). If a step needs the user's approval, "
            "it has not run yet and their decision releases it or skips it."
        )


class TestSparedRunHearsNoInterruption:
    """A selective cancel that deliberately SPARES the running task must not tell the executor it was stopped.

    The stop notice is drained by the running executor on its very next model call, so announcing
    one here makes it abandon work the user never cancelled — the exact opposite of what a targeted
    cancel means.
    """

    async def test_sparing_the_running_task_announces_no_interruption(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)
        await inbox().append("q2", "summarise my notes")

        await run_cancel_executor(config=config_for(), task_ids=["q2"])

        assert await inbox().read() == []

    async def test_cancelling_the_running_task_does_announce(
        self,
        fake_redis: AsyncRedisCommands,
        broadcast: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The other side of the guard: a real stop must still be recorded."""
        await fake_redis.set(LOCK_KEY, "stream-1:running-task", ex=EXECUTOR_BUSY_TTL)

        await run_cancel_executor(config=config_for(), task_ids=["running-task"])

        assert [entry.tag for entry in await inbox().read()] == [AgentTag.EXECUTOR_INTERRUPTED]


class TestSoleOpenForMessagesClamp:
    """When only one user message is open, over-inclusive handles ([1, 2] or [1, 4]) clamp cleanly."""

    async def test_over_inclusive_for_messages_clamps_to_sole_open_message(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        from app.agents.core.comms_ledger import close_ledger, open_ledger, still_open

        run_id = "clamp-run-1"
        open_ledger(run_id, {4: "m4"})
        try:
            cfg = await turn_config()
            cfg["configurable"]["comms_run"] = run_id
            response = await call_executor_with(
                config=cfg, task="check calendar", for_messages=[1, 4]
            )
            await drain_background_tasks()
            assert response.startswith("Handed to the executor")
            assert still_open(run_id) == {}
            assert len(spawned_runs) == 1
        finally:
            close_ledger(run_id)

    async def test_completely_wrong_for_messages_still_fails_loud(
        self, fake_redis: AsyncRedisCommands, spawned_runs: list[dict[str, Any]]
    ) -> None:
        from app.agents.core.comms_ledger import NotOpenError, close_ledger, open_ledger

        run_id = "clamp-run-2"
        open_ledger(run_id, {1: "m1"})
        try:
            cfg = await turn_config()
            cfg["configurable"]["comms_run"] = run_id
            with pytest.raises(NotOpenError):
                await call_executor_with(config=cfg, task="check calendar", for_messages=[99])
            assert spawned_runs == []
        finally:
            close_ledger(run_id)
