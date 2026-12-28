"""What the user is told when an executor run dies instead of finishing.

The crash path hands comms the run's terminal text. A raw exception string is
not a story, so comms invents one ("The browser task got cancelled partway
through... Want me to run it again?") — wrong about what happened AND an
invitation to re-run work that may have half-landed.
"""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis.aioredis
import pytest

from app.agents.core.background import executor_runner as er
from app.agents.core.background.executor_progress import read_progress
from app.agents.core.background.session import (
    ExecutorRun,
    RunKind,
    create_session,
    mark_executor_paused,
)
from app.agents.core.subagents.subagent_runner import SubagentExecutionContext, SubagentOutcome
from app.constants import executor as executor_constants
from app.constants.cache import EXECUTOR_TIME_SLOT_SECONDS
from app.constants.chat import TOOL_CALLS_CARD
from app.constants.executor import EXECUTOR_ERROR_PREP_FAILED
from app.models.user_models import AuthenticatedUser
from shared.py.analytics.catalog.agents import AgentRunFailed, AgentRunStarted
from tests.helpers import last_await


def _step(goal: str) -> dict[str, object]:
    """One browser step, as the run streams its card."""
    data = {"tool_name": "browser_python", "message": "Python", "inputs": {"goal": goal}}
    return {"tool_data": {"tool_name": TOOL_CALLS_CARD, "data": data}}


async def _run_with(
    side_effect: BaseException | SubagentOutcome,
    conversation_id: str = "conv-1",
    prepared: tuple[object, str | None] | None = None,
    streamed: Sequence[dict[str, object]] = (),
    task_id: str | None = "task-1",
) -> er._ExecutorResult:
    """Run _execute_executor with the graph execution raising side_effect, or returning it.

    prepared overrides what prepare_executor_execution returns as (ctx, error); streamed is
    what the run streams before it ends.
    """
    ctx = SimpleNamespace(config={}, configurable={})
    run = ExecutorRun(
        stream_id="stream-1",
        conversation_id=conversation_id,
        user=AuthenticatedUser(user_id="u1"),
        kind=RunKind.LIVE,
        task_id=task_id,
        user_message_id=None,
        bot_message_id=None,
    )

    async def stream(
        *, ctx: object, stream_writer: Callable[[dict[str, object]], None]
    ) -> SubagentOutcome:
        for frame in streamed:
            stream_writer(frame)
        if isinstance(side_effect, SubagentOutcome):
            return side_effect
        raise side_effect

    with (
        patch.object(
            er, "prepare_executor_execution", AsyncMock(return_value=prepared or (ctx, None))
        ),
        patch.object(er, "make_session_writer", lambda _sid: lambda _frame: None),
        patch.object(er, "execute_subagent_stream", stream),
    ):
        return await er._execute_executor("do the thing", {}, run)


@pytest.mark.unit
class TestExecutorCrashText:
    async def test_a_crash_never_hands_comms_the_raw_exception(self) -> None:
        result = await _run_with(RuntimeError("Watchdog timed out after 60s"))

        assert result.type == "error"
        assert "Watchdog timed out" not in result.text

    @pytest.mark.parametrize(
        "ends", [RuntimeError("boom"), SubagentOutcome(text="", answered=False)]
    )
    async def test_a_run_that_died_says_how_far_it_got(
        self, ends: BaseException | SubagentOutcome
    ) -> None:
        """A browser run died after six steps, and the user was told only that some of it may have happened."""
        steps = [_step("Opened the Goa results"), _step("Sorted by rating")]

        result = await _run_with(ends, streamed=steps)

        assert result.type == "error"
        assert result.text.startswith(executor_constants.EXECUTOR_CRASH_MESSAGE)
        first, last = (result.text.index(s) for s in ("Opened the Goa results", "Sorted by rating"))
        assert first < last

    @pytest.mark.parametrize(
        ("task_id", "holder"), [("task-1", "stream-1:task-1"), (None, "stream-1:")]
    )
    async def test_a_run_s_steps_are_kept_where_its_status_is_read(
        self, fake_redis: fakeredis.aioredis.FakeRedis, task_id: str | None, holder: str
    ) -> None:
        await _run_with(RuntimeError("boom"), streamed=[_step("Opened the page")], task_id=task_id)

        kept = await read_progress("conv-1", holder)
        assert [call.title for call in kept.calls] == ["Python"]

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
        self,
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

    assert last_await(finalize).args == (run, "", "final", None)
    assert last_await(finalize).kwargs == {"cut": er.RunCut.INTERRUPTED}


@pytest.mark.unit
@pytest.mark.regression
async def test_a_run_cut_off_by_a_deploy_goes_on_in_the_next_process(fake_redis: Any) -> None:
    """Prod, 2026-12-25: a deploy cut a run mid-step, logged its work cancelled, and the chat went silent."""
    run = ExecutorRun(
        stream_id="stream-1",
        conversation_id="conv-1",
        user=AuthenticatedUser(user_id="6812f0b3c9a14e2b7d5a91cc"),
        kind=RunKind.LIVE,
        task_id="task-1",
        user_message_id=None,
    )

    stopping = asyncio.Event()
    stopping.set()
    finalize, queued = AsyncMock(), AsyncMock()
    with (
        patch.object(er, "shutdown_requested", return_value=stopping),
        patch.object(er, "keep_alive", AsyncMock(return_value=MagicMock())),
        patch.object(er, "_execute_executor", AsyncMock(side_effect=asyncio.CancelledError)),
        patch.object(er, "_finalize_executor_run", finalize),
        patch.object(er, "queue_continuation", queued),
        patch("app.services.analytics_service.capture"),
    ):
        cut = await er.run_executor_background(run=run, task="do the thing", configurable={})

    assert cut is er.RunCut.PAUSED
    assert last_await(finalize).kwargs == {"cut": er.RunCut.PAUSED}
    conversation_id, item = last_await(queued).args
    assert (conversation_id, item["task"], item["paused_stream_id"]) == (
        "conv-1",
        "do the thing",
        "stream-1",
    )
    assert item["resumes"] is True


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

    assert last_await(finalize).args == (run, "the answer", "final", None)
    assert last_await(finalize).kwargs == {"cut": None}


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

    assert last_await(finalize).kwargs == {"cut": er.RunCut.PAUSED}


@pytest.mark.unit
class TestTheRunsTimeSlot:
    """The runner gives every run a time slot, and a continuation resumes its checkpoint."""

    async def _drive(
        self, run: ExecutorRun, outcome: SubagentOutcome, *, kept: dict[str, str] | None = None
    ) -> tuple[Any, Any]:
        snapshot = SimpleNamespace(metadata=kept)
        graph = MagicMock(aget_state=AsyncMock(return_value=snapshot))
        ctx = SubagentExecutionContext(
            subagent_graph=graph,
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
        return result, last_await(execute).kwargs["ctx"]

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
        assert ctx.slot_ends_with_process is True
        assert ctx.initial_state == {"messages": ["the task"]}
        assert (result.text, result.paused) == ("done", False)

    async def test_a_run_its_owner_continues_pauses_with_a_stopping_process_too(self) -> None:
        run = replace(self._run(resumes=False), owner_continues=True)

        _, ctx = await self._drive(run, SubagentOutcome(text="done"))

        assert ctx.slot_ends_with_process is True

    async def test_a_continuation_resumes_its_checkpoint_with_no_new_input(self) -> None:
        _, ctx = await self._drive(
            self._run(resumes=True),
            SubagentOutcome(text="done"),
            kept={"executor_task_id": "task-1"},
        )

        assert ctx.initial_state is None
        assert ctx.slot_ends_at == 1_000.0 + EXECUTOR_TIME_SLOT_SECONDS
        ctx.subagent_graph.aget_state.assert_awaited_once_with(ctx.config)
        # What the next continuation will read back.
        assert ctx.config["configurable"]["executor_task_id"] == "task-1"

    @pytest.mark.parametrize("kept", [None, {}, {"executor_task_id": "task-0"}])
    async def test_a_continuation_whose_thread_never_took_the_task_starts_from_it(
        self, kept: dict[str, str] | None
    ) -> None:
        """Resuming a thread that never got the task would end at once, undone."""
        _, ctx = await self._drive(self._run(resumes=True), SubagentOutcome(text="done"), kept=kept)

        assert ctx.initial_state == {"messages": ["the task"]}

    async def test_a_run_with_no_task_id_never_takes_a_thread_for_its_own(self) -> None:
        run = replace(self._run(resumes=True), task_id=None)
        _, ctx = await self._drive(run, SubagentOutcome(text="done"), kept={})

        assert ctx.initial_state == {"messages": ["the task"]}
        assert "executor_task_id" not in ctx.config["configurable"]

    async def test_a_run_whose_slot_ended_says_it_paused(self) -> None:
        result, _ = await self._drive(
            self._run(resumes=False), SubagentOutcome(text="", paused=True)
        )

        assert (result.type, result.paused, result.stopped) == ("final", True, False)
