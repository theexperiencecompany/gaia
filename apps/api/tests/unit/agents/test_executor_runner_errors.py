"""What the user is told when an executor run dies instead of finishing.

The crash path hands comms the run's terminal text. A raw exception string is
not a story, so comms invents one ("The browser task got cancelled partway
through... Want me to run it again?") — wrong about what happened AND an
invitation to re-run work that may have half-landed.
"""

import asyncio
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis.aioredis
import pytest

from app.agents.core.background import executor_runner as er
from app.agents.core.background.session import (
    ExecutorRun,
    RunKind,
    create_session,
    mark_executor_paused,
)
from app.agents.core.subagents.subagent_runner import SubagentExecutionContext, SubagentOutcome
from app.constants import executor as executor_constants
from app.constants.cache import EXECUTOR_TIME_SLOT_SECONDS
from app.constants.executor import EXECUTOR_ERROR_PREP_FAILED
from app.models.user_models import AuthenticatedUser
from app.schemas.browser_job import BrowserJobStatus
from app.services.browser import job_stop, jobs as jobs_mod
from shared.py.analytics.catalog.agents import AgentRunFailed, AgentRunStarted
from tests.browser_factories import make_browser_job_state


async def _run_with(
    side_effect: BaseException | SubagentOutcome,
    conversation_id: str = "conv-1",
    prepared: tuple[object, str | None] | None = None,
) -> er._ExecutorResult:
    """Run _execute_executor with the graph execution raising side_effect, or returning it.

    prepared overrides what prepare_executor_execution returns as (ctx, error).
    """
    ctx = SimpleNamespace(config={}, configurable={})
    run = ExecutorRun(
        stream_id="stream-1",
        conversation_id=conversation_id,
        user=AuthenticatedUser(user_id="u1"),
        kind=RunKind.LIVE,
        task_id="task-1",
        user_message_id=None,
        bot_message_id=None,
    )
    with (
        patch.object(
            er, "prepare_executor_execution", AsyncMock(return_value=prepared or (ctx, None))
        ),
        patch.object(er, "make_session_writer", lambda _sid: None),
        patch.object(
            er,
            "execute_subagent_stream",
            AsyncMock(return_value=side_effect)
            if isinstance(side_effect, SubagentOutcome)
            else AsyncMock(side_effect=side_effect),
        ),
    ):
        return await er._execute_executor("do the thing", {}, run)


@pytest.fixture
async def fake_cache(
    fake_redis: fakeredis.aioredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> fakeredis.aioredis.FakeRedis:
    """Back the job store with fakeredis; no worker runs here for the stop to abort."""
    monkeypatch.setattr(job_stop, "_abort_if_started", AsyncMock(return_value=False))
    return fake_redis


async def _running_job(conversation_id: str, job_id: str) -> None:
    await jobs_mod.set_latest_job(conversation_id, job_id)
    await jobs_mod.put_job_state(
        make_browser_job_state(
            job_id,
            status=BrowserJobStatus.RUNNING,
            task="t",
            conversation_id=conversation_id,
            user_id="u1",
            in_background=True,
        )
    )


@pytest.mark.unit
class TestExecutorCrashText:
    async def test_a_crash_never_hands_comms_the_raw_exception(self) -> None:
        result = await _run_with(RuntimeError("Watchdog timed out after 60s"))

        assert result.type == "error"
        assert "Watchdog timed out" not in result.text

    async def test_a_crash_tells_comms_not_to_offer_a_re_run(self) -> None:
        result = await _run_with(RuntimeError("boom"))

        assert result.text == executor_constants.EXECUTOR_CRASH_MESSAGE
        lowered = result.text.lower()
        assert "again" not in lowered
        assert "how they" in lowered or "how the user" in lowered

    async def test_an_exception_with_no_message_still_says_what_happened(self) -> None:
        # str(exc) is "" for plenty of real failures, and an empty error block is
        # exactly when comms invented a story and offered to re-run it.
        result = await _run_with(TimeoutError())

        assert result.type == "error"
        assert result.text == executor_constants.EXECUTOR_CRASH_MESSAGE

    async def test_a_user_stop_is_left_to_the_cancellation_path(self) -> None:
        # Swallowing CancelledError here would break cooperative cancellation:
        # a Stop is finalized as cancelled, not narrated as a crash.
        with pytest.raises(asyncio.CancelledError):
            await _run_with(asyncio.CancelledError())

    async def test_a_crash_reports_its_exception_type_as_the_failure_reason(self) -> None:
        crash = await _run_with(TimeoutError())

        assert crash.error_type == "TimeoutError"


@pytest.mark.unit
class TestAFailureBeforeOrInsteadOfARunNamesItsCause:
    async def test_a_prep_error_is_handed_on_verbatim_as_a_prep_failure(self) -> None:
        result = await _run_with(SubagentOutcome(text="unused"), prepared=(None, "no model"))

        assert result == er._ExecutorResult(
            "no model", "error", error_type=EXECUTOR_ERROR_PREP_FAILED
        )

    async def test_prep_with_no_context_and_no_error_still_says_what_failed(self) -> None:
        result = await _run_with(SubagentOutcome(text="unused"), prepared=(None, None))

        assert result == er._ExecutorResult(
            "Executor agent not available", "error", error_type=EXECUTOR_ERROR_PREP_FAILED
        )

    @pytest.mark.regression
    async def test_a_run_that_answered_nothing_is_a_failure_never_done(
        self, fake_cache: fakeredis.aioredis.FakeRedis
    ) -> None:
        ctx = SimpleNamespace(config={}, configurable={})
        with patch.object(er, "log") as mock_log:
            result = await _run_with(
                SubagentOutcome(text="unconfirmed", answered=False), prepared=(ctx, None)
            )

        assert (result.text, result.type, result.error_type) == (
            executor_constants.EXECUTOR_CRASH_MESSAGE,
            "error",
            executor_constants.EXECUTOR_ERROR_NO_ANSWER,
        )
        assert result.ctx is ctx
        mock_log.error.assert_called_once()
        message = mock_log.error.call_args.args[0]
        assert "without an answer" in message
        assert mock_log.error.call_args.kwargs == {"stream_id": "stream-1"}

    async def test_a_stopped_run_with_no_answer_is_left_to_the_cancellation_path(self) -> None:
        result = await _run_with(SubagentOutcome(text="", answered=False, stopped=True))

        assert result.type == "final"
        assert result.stopped is True


@pytest.mark.unit
class TestALivenessFailureIsAFailedRun:
    async def test_a_lost_liveness_write_is_started_then_failed(self) -> None:
        run = ExecutorRun(
            stream_id="stream-1",
            conversation_id="conv-1",
            user=AuthenticatedUser(user_id="6812f0b3c9a14e2b7d5a91cc"),
            kind=RunKind.LIVE,
            task_id="task-1",
            user_message_id=None,
            bot_message_id=None,
        )
        with (
            patch.object(er, "keep_alive", AsyncMock(side_effect=ConnectionError("down"))),
            patch("app.services.analytics_service.capture") as capture,
            pytest.raises(ConnectionError),
        ):
            await er.run_executor_background(run=run, task="do the thing", configurable={})

        assert [
            (type(c.args[1]), getattr(c.args[1], "reason", None)) for c in capture.call_args_list
        ] == [(AgentRunStarted, None), (AgentRunFailed, "ConnectionError")]


@pytest.mark.unit
@pytest.mark.regression
async def test_a_run_cancelled_mid_run_is_finalized_stopped_never_done() -> None:
    run = ExecutorRun(
        stream_id="stream-1",
        conversation_id="conv-1",
        user=AuthenticatedUser(user_id="6812f0b3c9a14e2b7d5a91cc"),
        kind=RunKind.LIVE,
        task_id="task-1",
        user_message_id=None,
        bot_message_id=None,
    )
    finalize = AsyncMock()
    with (
        patch.object(er, "keep_alive", AsyncMock(return_value=MagicMock())),
        patch.object(er, "_execute_executor", AsyncMock(side_effect=asyncio.CancelledError)),
        patch.object(er, "_finalize_executor_run", finalize),
        patch("app.services.analytics_service.capture"),
        pytest.raises(asyncio.CancelledError),
    ):
        await er.run_executor_background(run=run, task="do the thing", configurable={})

    assert finalize.await_args.args == (run, "", "final", None)
    assert finalize.await_args.kwargs == {"cut": er.RunCut.INTERRUPTED}


@pytest.mark.unit
async def test_a_cancel_after_the_run_answered_keeps_its_answer() -> None:
    run = ExecutorRun(
        stream_id="stream-1",
        conversation_id="conv-1",
        user=AuthenticatedUser(user_id="6812f0b3c9a14e2b7d5a91cc"),
        kind=RunKind.LIVE,
        task_id="task-1",
        user_message_id=None,
        bot_message_id=None,
    )
    finalize = AsyncMock()
    answered = er._ExecutorResult("the answer", "final")
    with (
        patch.object(er, "keep_alive", AsyncMock(return_value=MagicMock())),
        patch.object(er, "_execute_executor", AsyncMock(return_value=answered)),
        patch.object(er, "stop_requested", AsyncMock(side_effect=asyncio.CancelledError)),
        patch.object(er, "_finalize_executor_run", finalize),
        patch("app.services.analytics_service.capture"),
        pytest.raises(asyncio.CancelledError),
    ):
        await er.run_executor_background(run=run, task="do the thing", configurable={})

    assert finalize.await_args.args == (run, "the answer", "final", None)
    assert finalize.await_args.kwargs == {"cut": None}


@pytest.mark.unit
class TestOrphanedBrowserJob:
    """A failed run's message is the turn's only ending, so the job it left running must not speak.

    Measured: the executor spun on retrieve_tools and hit the step limit one
    second after enqueueing a browser job. Comms said nothing was done; the
    orphaned job ran three more minutes and delivered its own conclusion.
    """

    async def test_a_crash_cancels_the_job_left_in_flight(
        self, fake_cache: fakeredis.aioredis.FakeRedis
    ) -> None:
        await _running_job("conv-1", "job-1")

        result = await _run_with(RuntimeError("boom"))

        assert result.text == executor_constants.EXECUTOR_CRASH_MESSAGE
        assert await jobs_mod.job_cancel_requested("job-1") is True

    @pytest.mark.regression
    async def test_a_run_that_answered_nothing_cancels_the_job_left_in_flight(
        self, fake_cache: fakeredis.aioredis.FakeRedis
    ) -> None:
        await _running_job("conv-1", "job-1")

        result = await _run_with(SubagentOutcome(text="", answered=False))

        assert result.error_type == executor_constants.EXECUTOR_ERROR_NO_ANSWER
        assert await jobs_mod.job_cancel_requested("job-1") is True

    async def test_a_stalled_run_hands_on_its_report_and_cancels_the_job_left_in_flight(
        self, fake_cache: fakeredis.aioredis.FakeRedis
    ) -> None:
        await _running_job("conv-1", "job-1")

        result = await _run_with(SubagentOutcome(text="<run_stalled>report", stalled=True))

        assert (result.text, result.type) == ("<run_stalled>report", "final")
        assert await jobs_mod.job_cancel_requested("job-1") is True

    async def test_a_finished_run_leaves_its_job_running(
        self, fake_cache: fakeredis.aioredis.FakeRedis
    ) -> None:
        await _running_job("conv-1", "job-1")

        await _run_with(SubagentOutcome(text="done"))

        assert await jobs_mod.job_cancel_requested("job-1") is False

    async def test_another_conversations_job_is_left_alone(
        self, fake_cache: fakeredis.aioredis.FakeRedis
    ) -> None:
        await _running_job("conv-2", "job-2")

        await _run_with(RuntimeError("boom"))

        assert await jobs_mod.job_cancel_requested("job-2") is False

    async def test_a_redis_failure_still_hands_comms_the_runs_own_ending(
        self, fake_cache: fakeredis.aioredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(er, "stop_browser_job", AsyncMock(side_effect=ConnectionError("down")))

        result = await _run_with(RuntimeError("boom"))

        assert result.type == "error"
        assert result.text == executor_constants.EXECUTOR_CRASH_MESSAGE


@pytest.mark.unit
class TestTheOrphanCancelIsOnTheRunsRecord:
    """The cancel happens off-screen, so the run's own wide event is the only trace of it."""

    @staticmethod
    def _lines(log: MagicMock, level: str, phrase: str) -> list[Any]:
        return [c for c in getattr(log, level).call_args_list if phrase in (c.args[0] or "")]

    @pytest.mark.parametrize(
        "ending",
        [
            RuntimeError("boom"),
            SubagentOutcome(text="", answered=False),
            SubagentOutcome(text="<run_stalled>report", stalled=True),
        ],
        ids=["crash", "no-answer", "stalled"],
    )
    async def test_a_cancelled_job_is_named_with_its_conversation_and_stream(
        self, fake_cache: fakeredis.aioredis.FakeRedis, ending: BaseException | SubagentOutcome
    ) -> None:
        await _running_job("conv-1", "job-1")

        with patch.object(er, "log") as log:
            await _run_with(ending)

        [line] = self._lines(log, "warning", "Cancelled the browser job orphaned")
        assert line.kwargs == {
            "conversation_id": "conv-1",
            "stream_id": "stream-1",
            "browser": {"job_id": "job-1"},
        }

    async def test_a_run_that_left_no_job_records_no_cancel(
        self, fake_cache: fakeredis.aioredis.FakeRedis
    ) -> None:
        with patch.object(er, "log") as log:
            await _run_with(RuntimeError("boom"))

        assert self._lines(log, "warning", "Cancelled the browser job orphaned") == []

    async def test_a_cancel_that_could_not_reach_redis_is_recorded_with_its_cause(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(er, "stop_browser_job", AsyncMock(side_effect=ConnectionError("down")))

        with patch.object(er, "log") as log:
            await _run_with(RuntimeError("boom"))

        [line] = self._lines(log, "error", "Could not cancel the browser job")
        assert line.kwargs == {
            "conversation_id": "conv-1",
            "stream_id": "stream-1",
            "error": "down",
        }


@pytest.mark.unit
async def test_a_run_its_owner_cut_at_its_time_slot_is_finalized_paused() -> None:
    run = ExecutorRun(
        stream_id="stream-1",
        conversation_id="conv-1",
        user=AuthenticatedUser(user_id="6812f0b3c9a14e2b7d5a91cc"),
        kind=RunKind.LIVE,
        task_id="task-1",
        user_message_id=None,
        bot_message_id=None,
        owner_continues=True,
    )
    create_session("stream-1", RunKind.LIVE)
    mark_executor_paused("stream-1")
    finalize = AsyncMock()
    with (
        patch.object(er, "keep_alive", AsyncMock(return_value=MagicMock())),
        patch.object(er, "_execute_executor", AsyncMock(side_effect=asyncio.CancelledError)),
        patch.object(er, "_finalize_executor_run", finalize),
        patch("app.services.analytics_service.capture"),
        pytest.raises(asyncio.CancelledError),
    ):
        await er.run_executor_background(run=run, task="do the thing", configurable={})

    assert finalize.await_args.kwargs == {"cut": er.RunCut.PAUSED}


@pytest.mark.unit
class TestTheRunsTimeSlot:
    """The runner gives every run a time slot, and a continuation resumes its checkpoint."""

    async def _drive(self, run: ExecutorRun, outcome: SubagentOutcome) -> tuple[Any, Any]:
        ctx = SubagentExecutionContext(
            subagent_graph=MagicMock(),
            agent_name="executor_agent",
            config=cast(Any, {"configurable": {}}),
            configurable=cast(Any, {}),
            integration_id="executor",
            initial_state=cast(Any, {"messages": ["the task"]}),
        )
        execute = AsyncMock(return_value=outcome)
        with (
            patch.object(er, "prepare_executor_execution", AsyncMock(return_value=(ctx, None))),
            patch.object(er, "make_session_writer", lambda _sid: None),
            patch.object(er, "execute_subagent_stream", execute),
            patch(f"{er.__name__}.time.monotonic", return_value=1_000.0),
        ):
            result = await er._execute_executor("the task", {}, run)
        return result, execute.await_args.kwargs["ctx"]

    def _run(self, *, resumes: bool) -> ExecutorRun:
        return ExecutorRun(
            stream_id="stream-1",
            conversation_id="conv-1",
            user=AuthenticatedUser(user_id="u1"),
            kind=RunKind.LIVE,
            task_id="task-1",
            user_message_id=None,
            resumes=resumes,
        )

    async def test_a_new_run_starts_from_its_task_with_its_slot_ending_ahead(self) -> None:
        result, ctx = await self._drive(self._run(resumes=False), SubagentOutcome(text="done"))

        assert ctx.slot_ends_at == 1_000.0 + EXECUTOR_TIME_SLOT_SECONDS
        assert ctx.initial_state == {"messages": ["the task"]}
        assert (result.text, result.paused) == ("done", False)

    async def test_a_continuation_resumes_its_checkpoint_with_no_new_input(self) -> None:
        _, ctx = await self._drive(self._run(resumes=True), SubagentOutcome(text="done"))

        assert ctx.initial_state is None
        assert ctx.slot_ends_at == 1_000.0 + EXECUTOR_TIME_SLOT_SECONDS

    async def test_a_run_whose_slot_ended_says_it_paused(self) -> None:
        result, _ = await self._drive(
            self._run(resumes=False), SubagentOutcome(text="", paused=True)
        )

        assert (result.type, result.paused, result.stopped) == ("final", True, False)
