"""The tracked-todo executor entry: its lock, the wake it logs, how its outcome is read, the thread reset.

The run through the step and delivery runs end to end in
tests/integration/real/test_conversation_runtime_real.py.
"""

import asyncio
from collections.abc import Coroutine, Iterator
from contextlib import ExitStack
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID

import pytest

from app.agents.core.background import session as sess, todo_run
from app.agents.core.background.executor_queue import build_lock_value
from app.agents.core.background.executor_runner import RunCut
from app.agents.core.background.session import RunKind
from app.agents.core.background.todo_run import (
    ExecutorBusyError,
    PausedTodoRun,
    TodoRunCancelledError,
    TodoRunFailedError,
    TodoRunRequest,
    _finished_run,
    _todo_run_configurable,
    run_todo_on_executor,
)
from app.agents.core.background.todo_run_delivery import FinishedTodoRun
from app.agents.llm.lane import AgentRole
from app.constants.cache import BACKGROUND_EXECUTOR_WAIT_TIMEOUT, TODO_CONTINUATION_DELAY
from app.constants.log_tags import LogTag
from app.constants.notifications import ProactiveMessageClass
from app.constants.todos import CONTINUE_TRACKED_TODO_TASK
from app.db.repositories.conversation_entries import EMPTY_LOG_STATE
from app.models.agent_config import ConversationLine
from app.models.conversation_log_models import (
    ConversationState,
    LiveWork,
    LoggedEntry,
    Reply,
    ReplySettled,
    TodoWoke,
    WorkFinished,
    WorkOutcome,
)
from app.models.typed_answer import TypedAnswer
from app.models.user_models import AuthenticatedUser, OnboardingSubdocument
from app.services.checkpoint_thread_reset import ThreadReset
from app.services.conversation.outcome import EntryOutcome
from app.services.hil.their_words import TheirWords
from app.utils import background_tasks
from app.utils.background_tasks import IfCut
from app.utils.errors import ConversationNotFoundError
from shared.py.conversation_wire import ReplyOutcome
from tests.helpers import captured_wide_event, last_await
from tests.unit.services.conversation.log_helpers import todo_run as typed_todo_run

pytestmark = pytest.mark.unit

RUN = typed_todo_run()
REQUEST = TodoRunRequest(
    user=AuthenticatedUser(user_id="user-1"),
    todo_run=RUN,
    task="Execute the following scheduled task: Watch the Acme thread",
    conversation_id="run-conv",
    fresh_thread=False,
    their_words=TheirWords(("Tracked todo: Watch the Acme thread",)),
    answered=TypedAnswer(question="Which flat?", words="The one on Hill Road"),
)
WOKE = LoggedEntry(seq=3, at=datetime.now(UTC), entry=TodoWoke(id="todo:run_1", run=RUN))


def _done(task_id: str, *, reply: ReplyOutcome = ReplyOutcome.ANSWERED) -> EntryOutcome:
    settled = ReplySettled(
        id="a:settled",
        reply_id=task_id,
        outcome=reply,
        answers=("todo:run_1",),
        through=4,
        quote_target=None,
    )
    finished = WorkFinished(
        id=f"work:{task_id}:finished", task_id=task_id, outcome=WorkOutcome.DONE, report="report"
    )
    shown = Reply(id="a:reply", reply_id=task_id, attempt_id="a", text="written up")
    return EntryOutcome(settled=settled, reply=shown, work=(finished,))


@pytest.fixture(autouse=True)
def _clean_sessions() -> Iterator[None]:
    yield
    sess._sessions.clear()


class _Seams:
    """The Redis/Postgres/log seams around a run, each a mock recording into one shared order."""

    def __init__(self, order: list[str]) -> None:
        self.order = order
        self.reset = AsyncMock(side_effect=self._reset)
        self.release = AsyncMock()
        self.wake = AsyncMock(side_effect=self._wake)
        self.state = AsyncMock(return_value=EMPTY_LOG_STATE)
        self.outcome = AsyncMock(side_effect=self._outcome)
        self.finish = AsyncMock(return_value=None)
        self.task_ids: list[str] = []

    def _reset(self, *_args: object, **_kwargs: object) -> ThreadReset:
        self.order.append("reset")
        return ThreadReset(2, 0)

    def _wake(self, _request: TodoRunRequest, task_id: str) -> LoggedEntry:
        self.order.append("wake")
        self.task_ids.append(task_id)
        return WOKE

    def _outcome(self, *_args: object) -> EntryOutcome:
        return _done(self.task_ids[-1])


@pytest.fixture
def seams() -> Iterator[_Seams]:
    found = _Seams([])
    ports = SimpleNamespace(log=SimpleNamespace(state=found.state))
    configurable = {"user_id": "user-1", "stream_id": "s", "root_request_id": "root-run"}
    with ExitStack() as stack:
        stack.enter_context(patch.object(todo_run, "reset_conversation_threads", found.reset))
        stack.enter_context(patch.object(todo_run, "release_lock_if_owned", found.release))
        stack.enter_context(patch.object(todo_run, "_log_the_wake", found.wake))
        stack.enter_context(patch.object(todo_run, "runtime_ports", lambda: ports))
        stack.enter_context(patch.object(todo_run, "await_outcome", found.outcome))
        stack.enter_context(patch.object(todo_run, "finish_todo_run", found.finish))
        stack.enter_context(
            patch.object(todo_run, "_todo_run_configurable", AsyncMock(return_value=configurable))
        )
        yield found


def _recording_run(order: list[str]) -> AsyncMock:
    return AsyncMock(side_effect=lambda **_: order.append("run"))


async def test_a_conversation_already_running_the_executor_is_refused_before_spawning(
    seams: _Seams,
) -> None:
    spawned = AsyncMock()
    with (
        patch.object(todo_run, "claim_conversation", AsyncMock(return_value=False)),
        patch.object(todo_run, "run_executor_background", spawned),
        pytest.raises(ExecutorBusyError, match="already running in conversation run-conv"),
    ):
        await run_todo_on_executor(replace(REQUEST, fresh_thread=True))

    spawned.assert_not_called()
    # Refused before the lock was ever its own: another run's threads and the log are left alone.
    seams.reset.assert_not_awaited()
    seams.wake.assert_not_awaited()


async def test_the_run_is_logged_as_started_only_once_the_chat_is_its_own(seams: _Seams) -> None:
    started = AsyncMock(side_effect=lambda: seams.order.append("started"))
    run = _recording_run(seams.order)
    claim = AsyncMock(return_value=True)
    with (
        patch.object(todo_run, "claim_conversation", claim),
        patch.object(todo_run, "run_executor_background", run),
    ):
        await run_todo_on_executor(replace(REQUEST, on_started=started))

    assert seams.order == ["started", "wake", "run"]
    # Its calls are booked under its wake, where the turn that reports it will be too.
    configurable = last_await(run).kwargs["configurable"]
    assert configurable["booked_request_id"] == "run-conv:todo:run_1"
    dispatched = last_await(run).kwargs["run"]
    assert dispatched.task_id == seams.task_ids[0]
    assert UUID(dispatched.task_id).version == 4
    # The todo's job continues a run that ran past its slot, so the runner must not queue its own.
    assert (dispatched.owner_continues, dispatched.resumes) == (True, False)
    claim.assert_awaited_once_with(
        "run-conv", build_lock_value(dispatched.stream_id, dispatched.task_id), taking_over=None
    )
    (finished,) = last_await(seams.finish).args
    assert (finished.run_id, finished.write_up, finished.result_text) == (
        "run_1",
        "written up",
        "report",
    )


async def test_a_wake_the_log_refuses_frees_the_lock_and_runs_nothing(seams: _Seams) -> None:
    """Regression guard: the lock is taken before any run owns it, so nothing else would free it."""
    seams.wake.side_effect = TodoRunCancelledError("a Stop came first")
    spawned = AsyncMock()
    with (
        patch.object(todo_run, "claim_conversation", AsyncMock(return_value=True)),
        patch.object(todo_run, "run_executor_background", spawned),
        pytest.raises(TodoRunCancelledError, match="a Stop came first"),
    ):
        await run_todo_on_executor(REQUEST)

    spawned.assert_not_called()
    conversation_id, stream_id, task_id = last_await(seams.release).args
    assert conversation_id == "run-conv"
    assert stream_id and task_id


async def test_a_run_parked_on_an_approval_delivers_nothing_yet(seams: _Seams) -> None:
    def parked(*_args: object) -> ConversationState:
        work = LiveWork(
            task_id=seams.task_ids[-1],
            cause_through=3,
            answers=("todo:run_1",),
            pending_approvals=("a1",),
        )
        return EMPTY_LOG_STATE.model_copy(update={"work": (work,)})

    seams.state.side_effect = parked
    with (
        patch.object(todo_run, "claim_conversation", AsyncMock(return_value=True)),
        patch.object(todo_run, "run_executor_background", AsyncMock()),
    ):
        await run_todo_on_executor(REQUEST)

    seams.outcome.assert_not_awaited()
    seams.finish.assert_not_awaited()


class TestARunPastItsTimeSlot:
    """Prod: runs were cut at 25 minutes and redone from nothing, or told the user they stopped them."""

    async def test_one_still_mid_step_is_paused_and_handed_on_never_failed(
        self, seams: _Seams
    ) -> None:
        """Regression: a run past its wait was failed, and the retry redid it on a fresh thread."""
        paused_when_cut: list[bool] = []

        async def mid_step(*, run, task, configurable) -> None:
            try:
                await asyncio.Event().wait()
            finally:
                paused_when_cut.append(sess.executor_paused(run.stream_id))

        handed = AsyncMock()
        with (
            patch.object(todo_run, "claim_conversation", AsyncMock(return_value=True)),
            patch.object(todo_run, "run_executor_background", mid_step),
            patch.object(todo_run, "BACKGROUND_EXECUTOR_WAIT_TIMEOUT", 0.01),
            patch.object(todo_run, "hand_paused_run_to_job", handed),
        ):
            delivered = await run_todo_on_executor(REQUEST)

        assert delivered is None
        assert paused_when_cut == [True]
        (paused,) = last_await(handed).args
        assert (paused.task_id, paused.woke, paused.todo_run) == (
            seams.task_ids[0],
            WOKE,
            REQUEST.todo_run,
        )
        assert paused.root_request_id == "root-run"
        # What the user answered it stands for the rest of the run, however many slots it takes.
        assert paused.answered == REQUEST.answered
        seams.finish.assert_not_awaited()

    async def test_its_continuation_runs_nothing_for_work_a_stop_ended(self, seams: _Seams) -> None:
        paused = PausedTodoRun(
            todo_id=REQUEST.todo_run.todo_id,
            user_id="user-1",
            todo_run=REQUEST.todo_run,
            task=REQUEST.task,
            conversation_id=REQUEST.conversation_id,
            task_id="task-paused",
            woke=WOKE,
            paused_stream_id="s-paused",
            root_request_id=None,
        )
        run, released, claim = AsyncMock(), AsyncMock(), AsyncMock(return_value=True)
        with (
            patch.object(todo_run, "paused_work_open", AsyncMock(return_value=False)),
            patch.object(todo_run, "claim_conversation", claim),
            patch.object(todo_run, "release_lock_if_owned", released),
            patch.object(todo_run, "run_executor_background", run),
        ):
            assert await run_todo_on_executor(replace(REQUEST, continues=paused)) is None

        # The check follows the claim, so the lock the continuation took is given back.
        conversation_id, stream_id, task_id = last_await(released).args
        assert (conversation_id, task_id) == ("run-conv", "task-paused")
        assert last_await(claim).args[1] == build_lock_value(stream_id, task_id)
        run.assert_not_awaited()
        seams.finish.assert_not_awaited()

    async def test_a_hand_off_that_cannot_be_queued_ends_the_work_and_fails_loudly(
        self, seams: _Seams
    ) -> None:
        ended = AsyncMock()
        with (
            patch.object(todo_run, "claim_conversation", AsyncMock(return_value=True)),
            patch.object(
                todo_run, "run_executor_background", AsyncMock(return_value=RunCut.PAUSED)
            ),
            patch.object(
                todo_run, "hand_paused_run_to_job", AsyncMock(side_effect=ConnectionError("down"))
            ),
            patch.object(todo_run, "end_paused_work", ended),
            pytest.raises(
                TodoRunFailedError, match="^the paused run's continuation could not be queued$"
            ),
        ):
            await run_todo_on_executor(REQUEST)

        conversation_id, user_id, task_id, stream_id = last_await(ended).args
        assert (conversation_id, user_id, task_id) == ("run-conv", "user-1", seams.task_ids[0])
        assert stream_id

    async def test_one_that_paused_itself_is_handed_on(self, seams: _Seams) -> None:
        handed = AsyncMock()
        with (
            patch.object(todo_run, "claim_conversation", AsyncMock(return_value=True)),
            patch.object(
                todo_run, "run_executor_background", AsyncMock(return_value=RunCut.PAUSED)
            ),
            patch.object(todo_run, "hand_paused_run_to_job", handed),
        ):
            assert await run_todo_on_executor(REQUEST) is None

        handed.assert_awaited_once()
        seams.outcome.assert_not_awaited()

    async def test_its_continuation_resumes_the_same_work_and_delivers_it(
        self, seams: _Seams
    ) -> None:
        paused = PausedTodoRun(
            todo_id=REQUEST.todo_run.todo_id,
            user_id="user-1",
            todo_run=REQUEST.todo_run,
            task=REQUEST.task,
            conversation_id=REQUEST.conversation_id,
            task_id="task-paused",
            woke=WOKE,
            paused_stream_id="s-paused",
            root_request_id="root-1",
        )
        seams.task_ids.append("task-paused")
        run = AsyncMock(return_value=None)
        is_open, claim = AsyncMock(return_value=True), AsyncMock(return_value=True)
        with (
            patch.object(todo_run, "paused_work_open", is_open),
            patch.object(todo_run, "claim_conversation", claim),
            patch.object(todo_run, "run_executor_background", run),
        ):
            finished = await run_todo_on_executor(
                replace(REQUEST, fresh_thread=True, continues=paused)
            )

        is_open.assert_awaited_once_with("run-conv", "user-1", "task-paused")
        # The paused run's kept lock passes to the continuation in one step.
        assert last_await(claim).kwargs == {
            "taking_over": build_lock_value("s-paused", "task-paused")
        }
        dispatched = last_await(run).kwargs["run"]
        assert (dispatched.task_id, dispatched.resumes) == ("task-paused", True)
        # Every slot of the run spends one per-request token ceiling.
        assert last_await(run).kwargs["configurable"]["root_request_id"] == "root-1"
        seams.wake.assert_not_awaited()
        seams.reset.assert_not_awaited()
        assert finished is not None
        seams.finish.assert_awaited_once()


class _RunMidCall:
    """A run parked in a long call; its finalize waits for release, so a test holds the job's wait open."""

    def __init__(self) -> None:
        self.mid_call = asyncio.Event()
        self.finalizing = asyncio.Event()
        self.release = asyncio.Event()
        self.ended: list[str] = []

    async def __call__(self, *, run, task, configurable) -> None:
        self.ended.append(run.stream_id)
        self.mid_call.set()
        try:
            await asyncio.Event().wait()
        finally:
            self.finalizing.set()
            await self.release.wait()
            self.ended.append("finalized")


class TestACancelledJob:
    """An aborted job's shielded run must not outlive it holding the chat; a deploy's goes on elsewhere."""

    @pytest.mark.regression
    async def test_a_deploy_hands_the_run_to_the_next_process_instead_of_starting_it_over(
        self, seams: _Seams
    ) -> None:
        """The job's retry ran the whole todo again on an empty thread, repeating what it had done."""
        run, stop = _RunMidCall(), AsyncMock(return_value=[])
        run.release.set()
        stopping = asyncio.Event()
        stopping.set()
        with (
            self._seamed(run, stop),
            patch.object(todo_run, "shutdown_requested", return_value=stopping),
            patch.object(todo_run, "hand_paused_run_to_job", new_callable=AsyncMock) as handed,
        ):
            job = await self._cancelled_mid_call(run)
            assert await job is None

        stop.assert_not_awaited()
        paused = last_await(handed).args[0]
        assert (paused.todo_id, paused.paused_stream_id) == (RUN.todo_id, run.ended[0])
        assert run.ended[-1] == "finalized"
        seams.finish.assert_not_awaited()

    @staticmethod
    async def _cancelled_mid_call(run: _RunMidCall) -> asyncio.Task[FinishedTodoRun | None]:
        job = asyncio.create_task(run_todo_on_executor(REQUEST))
        await run.mid_call.wait()
        job.cancel()
        return job

    @staticmethod
    def _seamed(run: _RunMidCall, stop: AsyncMock) -> ExitStack:
        stack = ExitStack()
        stack.enter_context(
            patch.object(todo_run, "claim_conversation", AsyncMock(return_value=True))
        )
        stack.enter_context(patch.object(todo_run, "run_executor_background", run))
        stack.enter_context(patch.object(todo_run, "stop_stream", stop))
        return stack

    @pytest.mark.regression
    async def test_the_run_is_stopped_and_its_finalize_awaited_before_the_job_ends(
        self, seams: _Seams
    ) -> None:
        run, stop = _RunMidCall(), AsyncMock(return_value=[])
        with self._seamed(run, stop):
            job = await self._cancelled_mid_call(run)
            await run.finalizing.wait()
            assert not job.done()
            run.release.set()
            with pytest.raises(asyncio.CancelledError):
                await job

        stream_id = run.ended[0]
        stop.assert_awaited_once_with("run-conv", stream_id)
        assert run.ended == [stream_id, "finalized"]
        seams.finish.assert_not_awaited()

    @pytest.mark.regression
    async def test_a_finalize_that_hangs_does_not_hold_the_job_past_its_bound(
        self, seams: _Seams
    ) -> None:
        run = _RunMidCall()
        async with captured_wide_event() as event:
            with (
                self._seamed(run, AsyncMock(return_value=[])),
                patch.object(todo_run, "TODO_RUN_STOP_FINALIZE_SECONDS", 0),
            ):
                job = await self._cancelled_mid_call(run)
                with pytest.raises(asyncio.CancelledError):
                    await job

        assert "finalized" not in run.ended
        assert event.get("tracked_todo") == {"stopped_with_job": True, "finalize_cut_off": True}

    @pytest.mark.regression
    async def test_a_stop_that_fails_still_cuts_the_run_off_and_the_job_ends_cancelled(
        self, seams: _Seams
    ) -> None:
        """A stop error that replaced the cancel read as a failed attempt: retried, and on a recurring todo given up."""
        run = _RunMidCall()
        run.release.set()
        async with captured_wide_event() as event:
            with self._seamed(run, AsyncMock(side_effect=ConnectionError("redis down"))):
                job = await self._cancelled_mid_call(run)
                with pytest.raises(asyncio.CancelledError):
                    await job

        assert run.ended[-1] == "finalized"
        assert [e["error_type"] for e in event["errors"]] == ["ConnectionError"]

    @pytest.mark.regression
    async def test_a_stop_that_stalls_is_bounded_and_still_cuts_the_run_off(
        self, seams: _Seams
    ) -> None:
        run = _RunMidCall()
        run.release.set()

        async def stalls(*_: object) -> None:
            await asyncio.Event().wait()

        with (
            self._seamed(run, AsyncMock(side_effect=stalls)),
            patch.object(todo_run, "TODO_RUN_STOP_REQUEST_SECONDS", 0),
        ):
            job = await self._cancelled_mid_call(run)
            with pytest.raises(asyncio.CancelledError):
                await job

        assert run.ended[-1] == "finalized"


class TestWhatTheRunsReplySettledTo:
    def test_a_written_up_run_is_handed_on_with_its_report_and_its_write_up(self) -> None:
        finished = _finished_run(REQUEST, "t1", _done("t1"))
        assert (finished.reply, finished.write_up, finished.result_text) == (
            ReplyOutcome.ANSWERED,
            "written up",
            "report",
        )

    def test_an_urgent_run_is_handed_on_as_urgent(self) -> None:
        urgent = replace(
            REQUEST, todo_run=RUN.model_copy(update={"message_class": ProactiveMessageClass.URGENT})
        )
        finished = _finished_run(urgent, "t1", _done("t1"))
        assert finished.message_class is ProactiveMessageClass.URGENT

    def test_a_silent_write_up_is_handed_on_as_silent(self) -> None:
        finished = _finished_run(REQUEST, "t1", _done("t1", reply=ReplyOutcome.SILENT))
        assert finished.reply is ReplyOutcome.SILENT

    def test_a_run_a_stop_dropped_before_any_reply_is_reported_stopped(self) -> None:
        """Regression: a stopped run returned as if it finished, so the worker moved on as a success."""
        with pytest.raises(TodoRunCancelledError, match="stopped the run in conversation run-conv"):
            _finished_run(REQUEST, "t1", EntryOutcome(settled=None, reply=None, work=()))

    def test_a_run_whose_write_up_was_stopped_is_reported_stopped(self) -> None:
        done = _done("t1")
        assert done.settled is not None
        stopped = done.settled.model_copy(update={"outcome": ReplyOutcome.STOPPED})
        with pytest.raises(TodoRunCancelledError):
            _finished_run(REQUEST, "t1", EntryOutcome(stopped, done.reply, done.work))

    @pytest.mark.parametrize("ended", [WorkOutcome.FAILED, WorkOutcome.LOST])
    def test_work_that_did_not_finish_fails_the_run_with_its_report(
        self, ended: WorkOutcome
    ) -> None:
        done = _done("t1")
        failed = done.work[0].model_copy(update={"outcome": ended, "report": "the inbox timed out"})
        with pytest.raises(TodoRunFailedError, match="the inbox timed out"):
            _finished_run(REQUEST, "t1", EntryOutcome(done.settled, done.reply, (failed,)))


class TestTheExecutorThreadReset:
    async def test_a_new_run_starts_from_an_empty_executor_thread_keeping_the_chats_own(
        self, seams: _Seams
    ) -> None:
        run = _recording_run(seams.order)
        with (
            patch.object(todo_run, "claim_conversation", AsyncMock(return_value=True)),
            patch.object(todo_run, "run_executor_background", run),
            patch.object(todo_run, "log") as log,
        ):
            await run_todo_on_executor(replace(REQUEST, fresh_thread=True))

        seams.reset.assert_awaited_once_with("run-conv", keep_conversation_thread=True)
        assert seams.order.index("reset") < seams.order.index("run")
        log.set_ns.assert_any_call("tracked_todo", threads_reset=2, threads_skipped_inflight=0)
        log.warning.assert_not_called()

    async def test_with_no_checkpointer_the_reset_is_skipped_loudly(self, seams: _Seams) -> None:
        """A dev box has no Postgres checkpointer, so there is no persisted thread to replay."""
        seams.reset.side_effect = None
        seams.reset.return_value = None
        with (
            patch.object(todo_run, "claim_conversation", AsyncMock(return_value=True)),
            patch.object(todo_run, "run_executor_background", AsyncMock()),
            patch.object(todo_run, "log") as log,
        ):
            await run_todo_on_executor(replace(REQUEST, fresh_thread=True))

        log.warning.assert_called_once_with(
            f"{LogTag.TODO} Todo chat executor-thread reset skipped — no checkpointer pool",
            conversation_id="run-conv",
        )

    async def test_an_approval_resume_continues_the_thread_it_parked(self, seams: _Seams) -> None:
        with (
            patch.object(todo_run, "claim_conversation", AsyncMock(return_value=True)),
            patch.object(todo_run, "run_executor_background", AsyncMock()),
        ):
            await run_todo_on_executor(REQUEST)

        seams.reset.assert_not_awaited()

    async def test_a_failed_reset_fails_the_run_before_it_starts_and_frees_the_lock(
        self, seams: _Seams
    ) -> None:
        """Regression: a failed reset was only logged, so the run quietly replayed the previous run's thread."""
        seams.reset.side_effect = RuntimeError("postgres is down")
        run = AsyncMock()
        with (
            patch.object(todo_run, "claim_conversation", AsyncMock(return_value=True)),
            patch.object(todo_run, "run_executor_background", run),
            pytest.raises(RuntimeError, match="postgres is down"),
        ):
            await run_todo_on_executor(replace(REQUEST, fresh_thread=True))

        run.assert_not_called()
        seams.wake.assert_not_awaited()
        assert last_await(seams.release).args[0] == "run-conv"


async def test_a_run_nobody_asked_for_in_words_claims_none_and_long_ones_stay_whole() -> None:
    built = AsyncMock(return_value={"configurable": {"thread_id": "run-conv"}})
    chat: tuple[ConversationLine, ...] = (
        {"speaker": "user", "text": "pay the rent"},
        {"speaker": "assistant", "text": "From which account?"},
    )
    with patch.object(todo_run, "build_agent_config", built):
        await _todo_run_configurable(
            replace(REQUEST, their_words=TheirWords(), answered=None), "stream-1"
        )
        nobody = last_await(built).kwargs["turn"]
        await _todo_run_configurable(
            replace(
                REQUEST,
                their_words=TheirWords(("pay the rent",), chat),
                answered=TypedAnswer(question="Pay it on the 1st?", words="y" * 9_000),
            ),
            "stream-1",
        )
        answered = last_await(built).kwargs["turn"]

    # Memory still searches by the todo's name; only what may let a call run is left out.
    # A long message is as likely to end on "but send nothing yet" as to start on it.
    assert (nobody.user_messages, nobody.user_request) == ([], "Watch the Acme thread")
    assert answered.user_messages == ["pay the rent", "y" * 9_000]
    assert nobody.answered is None
    # GAIA's own lines say what a bare "yes" answers; they come beside the user's words, never as them.
    assert nobody.recent_conversation == []
    assert answered.recent_conversation == [
        chat[0],
        {"speaker": "assistant", "text": "Pay it on the 1st?"},
        {"speaker": "user", "text": "y" * 9_000},
    ]


async def test_the_executor_config_is_a_background_run_bound_to_the_todo() -> None:
    """What a comms turn would have handed the executor, built without one."""
    user = AuthenticatedUser(
        user_id="user-1",
        email="u@gaia.local",
        onboarding=OnboardingSubdocument.model_validate(
            {"preferences": {"profession": "engineer"}, "writing_style": {"summary": "terse"}}
        ),
    )
    request = replace(REQUEST, user=user, task="brief", integration_ids=("gmail",))
    built = AsyncMock(return_value={"configurable": {"thread_id": "run-conv"}})
    with patch.object(todo_run, "build_agent_config", built):
        configurable = await _todo_run_configurable(request, "stream-1")

    assert configurable == {
        "thread_id": "run-conv",
        "stream_id": "stream-1",
        "integration_ids": ["gmail"],
    }
    kwargs = last_await(built).kwargs
    assert kwargs["identity"].conversation_id == "run-conv"
    assert kwargs["identity"].agent_name == "executor_agent"
    assert kwargs["identity"].user["user_id"] == "user-1"
    assert kwargs["lane"].role is AgentRole.EXECUTOR
    turn = kwargs["turn"]
    assert (turn.active_todo_id, turn.execution_mode) == ("todo_1", "background")
    assert turn.user_messages == ["Tracked todo: Watch the Acme thread", "The one on Hill Road"]
    assert turn.user_preferences == {"profession": "engineer"}
    assert turn.writing_style == {"summary": "terse"}


async def test_a_run_held_to_app_reads_hands_that_to_its_executor() -> None:
    built = AsyncMock(return_value={"configurable": {"thread_id": "run-conv"}})
    with patch.object(todo_run, "build_agent_config", built):
        await _todo_run_configurable(replace(REQUEST, apps_read_only=True), "stream-1")

    assert last_await(built).kwargs["turn"].apps_read_only is True


async def test_the_executors_memory_recall_queries_the_todo_title_not_its_brief() -> None:
    """Recalling on the 8-20k-char brief cost a median 5.2s per todo run start in prod."""
    request = replace(REQUEST, task="Canvas (canvas.md):\n" + "notes " * 3000)
    built = AsyncMock(return_value={"configurable": {"thread_id": "run-conv"}})
    with patch.object(todo_run, "build_agent_config", built):
        await _todo_run_configurable(request, "stream-1")

    assert last_await(built).kwargs["turn"].user_request == "Watch the Acme thread"


class TestARunThatFinishedHandsItsResultOn:
    """run_todo_on_executor past the wait: the run it spawned, the outcome it reads, what it hands on."""

    async def test_a_finished_run_is_read_off_the_log_and_handed_to_delivery(
        self, seams: _Seams
    ) -> None:
        names: list[str | None] = []
        real_spawn = background_tasks.spawn_background_task

        def spawn(
            coro: Coroutine[object, object, None], *, if_cut: IfCut, name: str | None = None
        ) -> asyncio.Task[None]:
            names.append(name)
            return real_spawn(coro, if_cut=if_cut, name=name)

        live_session: list[bool] = []

        async def _run(*, run: object, task: str, configurable: object) -> None:
            session = sess._sessions.get(getattr(run, "stream_id", ""))
            live_session.append(session is not None and session.executor_spawned)

        run_executor = AsyncMock(side_effect=_run)
        with (
            patch.object(todo_run, "claim_conversation", AsyncMock(return_value=True)),
            patch.object(todo_run, "run_executor_background", run_executor),
            patch.object(todo_run, "spawn_background_task", spawn),
            patch.object(todo_run, "hand_unfinished_run_to_job", AsyncMock()) as handed,
        ):
            await run_todo_on_executor(REQUEST)

        assert names == [todo_run.TODO_EXECUTOR_TASK_NAME]
        assert live_session == [True]
        assert last_await(seams.wake).args == (REQUEST, seams.task_ids[-1])
        kwargs = last_await(run_executor).kwargs
        assert kwargs["task"] == REQUEST.task
        assert kwargs["configurable"] == {
            "user_id": "user-1",
            "stream_id": "s",
            "root_request_id": "root-run",
            "booked_request_id": "run-conv:todo:run_1",
        }
        run = kwargs["run"]
        task_id = seams.task_ids[-1]
        assert (run.conversation_id, run.task_id, run.kind) == ("run-conv", task_id, RunKind.LIVE)
        assert run.stream_id and run.stream_id != task_id
        assert run.user_message_id is None
        assert run.t_dispatch_perf is not None
        seams.state.assert_awaited_once_with("run-conv", "user-1")
        log_port, conversation_id, user_id, woke, timeout = last_await(seams.outcome).args
        assert log_port.state is seams.state
        assert (conversation_id, user_id, woke) == ("run-conv", "user-1", WOKE)
        assert timeout == BACKGROUND_EXECUTOR_WAIT_TIMEOUT
        (finished,) = last_await(seams.finish).args
        assert finished == _finished_run(REQUEST, task_id, _done(task_id))
        handed.assert_not_awaited()

    async def test_a_run_delivery_could_not_finish_is_handed_to_a_job(self, seams: _Seams) -> None:
        undone = object()
        seams.finish.return_value = undone
        with (
            patch.object(todo_run, "claim_conversation", AsyncMock(return_value=True)),
            patch.object(todo_run, "run_executor_background", AsyncMock()),
            patch.object(todo_run, "hand_unfinished_run_to_job", AsyncMock()) as handed,
        ):
            await run_todo_on_executor(REQUEST)

        handed.assert_awaited_once_with(undone)

    async def test_a_run_whose_chat_was_deleted_delivers_nothing(self, seams: _Seams) -> None:
        seams.state.side_effect = ConversationNotFoundError("gone")
        with (
            patch.object(todo_run, "claim_conversation", AsyncMock(return_value=True)),
            patch.object(todo_run, "run_executor_background", AsyncMock()),
        ):
            async with captured_wide_event() as event:
                await run_todo_on_executor(REQUEST)

        assert event["tracked_todo"] == {"chat_deleted": True}
        seams.outcome.assert_not_awaited()
        seams.finish.assert_not_awaited()

    async def test_a_parked_run_says_so_on_its_wide_event(self, seams: _Seams) -> None:
        def parked(*_args: object) -> ConversationState:
            work = LiveWork(
                task_id=seams.task_ids[-1],
                cause_through=3,
                answers=("todo:run_1",),
                pending_approvals=("a1",),
            )
            other = work.model_copy(update={"task_id": "someone-else"})
            return EMPTY_LOG_STATE.model_copy(update={"work": (other, work)})

        seams.state.side_effect = parked
        with (
            patch.object(todo_run, "claim_conversation", AsyncMock(return_value=True)),
            patch.object(todo_run, "run_executor_background", AsyncMock()),
        ):
            async with captured_wide_event() as event:
                await run_todo_on_executor(REQUEST)

        assert event["tracked_todo"] == {"parked_on_approval": True}

    async def test_another_tasks_live_work_does_not_park_this_run(self, seams: _Seams) -> None:
        other = LiveWork(task_id="someone-else", cause_through=3, answers=(), pending_approvals=())
        seams.state.return_value = EMPTY_LOG_STATE.model_copy(update={"work": (other,)})
        with (
            patch.object(todo_run, "claim_conversation", AsyncMock(return_value=True)),
            patch.object(todo_run, "run_executor_background", AsyncMock()),
        ):
            await run_todo_on_executor(REQUEST)

        seams.finish.assert_awaited_once()


class TestTheFinishedRunsFields:
    def test_it_carries_the_runs_own_word_that_nothing_is_for_the_user(self) -> None:
        done = _done("t1")
        quiet = done.work[0].model_copy(update={"nothing_for_user": True})

        finished = _finished_run(REQUEST, "t1", EntryOutcome(done.settled, done.reply, (quiet,)))

        assert finished.nothing_for_user is True
        assert (finished.run_id, finished.todo_id, finished.user_id) == (
            RUN.run_id,
            RUN.todo_id,
            "user-1",
        )
        assert (finished.conversation_id, finished.trigger_type) == ("run-conv", RUN.trigger_type)

    @pytest.mark.parametrize(("awaits", "asked"), [(True, True), (False, False)])
    def test_it_carries_whether_the_run_waits_on_the_users_answer(
        self, awaits: bool, asked: bool
    ) -> None:
        done = _done("t1")
        work = done.work[0].model_copy(update={"awaits_decision": awaits})

        finished = _finished_run(REQUEST, "t1", EntryOutcome(done.settled, done.reply, (work,)))

        assert finished.asked is asked

    def test_work_that_never_finished_fails_the_run_saying_so(self) -> None:
        done = _done("t1")
        other = done.work[0].model_copy(update={"task_id": "t2"})

        with pytest.raises(TodoRunFailedError) as raised:
            _finished_run(REQUEST, "t1", EntryOutcome(done.settled, done.reply, (other,)))

        assert str(raised.value) == "its work never finished"


async def test_a_first_hand_off_is_due_once_its_job_let_go_of_the_todos_lock() -> None:
    """Another server picking it up at once found the lock held and put it off a whole minute."""
    paused = PausedTodoRun(
        todo_id=RUN.todo_id,
        user_id="user-1",
        todo_run=RUN,
        task=REQUEST.task,
        conversation_id="run-conv",
        task_id="task-1",
        woke=WOKE,
        paused_stream_id="s-paused",
        root_request_id="root-1",
    )
    with (
        patch.object(todo_run, "hold_paused_work", AsyncMock()) as held,
        patch(f"{todo_run.__name__}.RedisPoolManager.get_pool", AsyncMock()),
        patch.object(todo_run, "enqueue_worker_job", AsyncMock()) as enqueue,
    ):
        await todo_run.hand_paused_run_to_job(paused)

    held.assert_awaited_once_with("run-conv", "task-1", TODO_CONTINUATION_DELAY)
    assert last_await(enqueue).args[3] == 0
    assert last_await(enqueue).kwargs == {"_defer_by": TODO_CONTINUATION_DELAY}


async def test_a_paused_run_is_held_alive_until_its_continuation_is_due() -> None:
    paused = PausedTodoRun(
        todo_id=RUN.todo_id,
        user_id="user-1",
        todo_run=RUN,
        task=REQUEST.task,
        conversation_id="run-conv",
        task_id="task-1",
        woke=WOKE,
        paused_stream_id="s-paused",
        root_request_id="root-1",
    )
    pool = object()
    with (
        patch.object(todo_run, "hold_paused_work", AsyncMock()) as held,
        patch(f"{todo_run.__name__}.RedisPoolManager.get_pool", AsyncMock(return_value=pool)),
        patch.object(todo_run, "enqueue_worker_job", AsyncMock()) as enqueue,
    ):
        await todo_run.hand_paused_run_to_job(paused, attempt=2, after=timedelta(minutes=3))

    held.assert_awaited_once_with("run-conv", "task-1", timedelta(minutes=3))
    enqueue.assert_awaited_once_with(
        pool, CONTINUE_TRACKED_TODO_TASK, paused, 2, _defer_by=timedelta(minutes=3)
    )
