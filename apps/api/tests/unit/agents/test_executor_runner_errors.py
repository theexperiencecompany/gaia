"""What the user is told when an executor run dies instead of finishing.

The crash path hands comms the run's terminal text. A raw exception string is
not a story, so comms invents one ("The browser task got cancelled partway
through... Want me to run it again?") — wrong about what happened AND an
invitation to re-run work that may have half-landed.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from langgraph.errors import GraphRecursionError
import pytest

from app.agents.core.background import executor_runner as er
from app.agents.core.background.session import ExecutorRun, RunKind
from app.agents.core.subagents.subagent_runner import SubagentOutcome
from app.constants import executor as executor_constants
from app.constants.executor import (
    EXECUTOR_ERROR_PREP_FAILED,
    EXECUTOR_STEP_LIMIT_MESSAGE,
)
from app.models.user_models import AuthenticatedUser
from shared.py.analytics.catalog.agents import AgentRunFailed, AgentRunStarted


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

    async def test_the_recursion_limit_keeps_its_own_actionable_message(self) -> None:
        result = await _run_with(GraphRecursionError("limit"))

        assert result.text == EXECUTOR_STEP_LIMIT_MESSAGE

    async def test_a_crash_reports_its_exception_type_as_the_failure_reason(self) -> None:
        crash = await _run_with(TimeoutError())
        step_limit = await _run_with(GraphRecursionError("limit"))

        assert crash.error_type == "TimeoutError"
        assert step_limit.error_type == "GraphRecursionError"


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
