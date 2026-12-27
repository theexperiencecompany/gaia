"""Run a task on the executor in its own chat, logged so the conversation step writes its result up.

Comms has no work tools, so a comms hop in front of a background task run only
paraphrased the brief. The executor does the work: the run is a TodoWoke entry in
the task's chat and work that answers it, and the reply the step writes for that
work is the run's write-up, which the task engine sends on.

The chat is reused across runs, but each new run starts from an empty executor
thread: what it needs of earlier runs comes from the task's canvas and activity,
never from a replayed checkpoint. An approval resume continues the thread, and so does
a run that ran past its time slot: it pauses, and a fresh job resumes its checkpoint.
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
import time
from typing import cast
from uuid import uuid4

from langgraph.constants import CONF
from pydantic import BaseModel, ConfigDict

from app.agents.core.background.executor_queue import (
    build_lock_value,
    claim_conversation,
    release_lock_if_owned,
)
from app.agents.core.background.executor_runner import (
    RunCut,
    end_paused_work,
    paused_work_open,
    run_executor_background,
)
from app.agents.core.background.running_registry import stop_stream
from app.agents.core.background.session import (
    ExecutorRun,
    RunIdentity,
    RunKind,
    mark_executor_paused,
    mark_executor_spawned,
)
from app.agents.llm.lane import AgentRole
from app.constants.agents import stalled_report
from app.constants.cache import (
    BACKGROUND_EXECUTOR_WAIT_TIMEOUT,
    TODO_RUN_STOP_FINALIZE_SECONDS,
    TODO_RUN_STOP_REQUEST_SECONDS,
)
from app.constants.log_tags import LogTag
from app.constants.notifications import ProactiveMessageClass
from app.core.shutdown_signal import shutdown_requested
from app.helpers.agent_helpers import (
    AgentIdentity,
    AgentLane,
    AgentTurn,
    build_agent_config,
)
from app.models.agent_config import AgentConfigurable, AgentConfigurableView
from app.models.agent_models import agent_user_context
from app.models.arq_payload import ArqPayload
from app.models.conversation_log_models import LoggedEntry, TodoRun, TodoWoke, WorkOutcome
from app.models.task_record_models import RunRecord
from app.models.typed_answer import TypedAnswer
from app.models.user_models import AuthenticatedUser
from app.models.workflow_models import TriggerType
from app.services.checkpoint_thread_reset import reset_conversation_threads
from app.services.conversation.log import accept
from app.services.conversation.outcome import EntryOutcome, await_outcome
from app.services.conversation.request_booking import request_id
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.work_log import record_work_carried
from app.services.hil.their_words import TheirWords
from app.utils.background_tasks import spawn_background_task
from app.utils.errors import ConversationNotFoundError
from app.utils.user_preferences_utils import onboarding_preferences
from shared.py.conversation_wire import ImageData, ReplyOutcome, ToolDataEntry
from shared.py.wide_events import log

TODO_EXECUTOR_TASK_NAME = "task-executor-run"


class TodoRunFailedError(RuntimeError):
    """The executor ended a task run in an error, or never finished it."""


class TodoRunStuckError(TodoRunFailedError):
    """The executor stopped getting anywhere, with nothing to show for it."""


class ExecutorBusyError(RuntimeError):
    """Another executor run holds the task's chat, so this run never started."""


class TodoRunCancelledError(RuntimeError):
    """The user stopped the run from its chat before it finished."""


class FinishedTodoRun(BaseModel):
    """What a finished run found and said, as much as telling the user of it needs."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    todo_id: str
    user_id: str
    conversation_id: str
    trigger_type: TriggerType
    #: The run's own report: its record, never a message.
    result_text: str
    #: The reply that reported the run, and how it settled.
    write_up: str
    reply: ReplyOutcome
    #: The run's own finish_task declaration: result_text is its record, not a message.
    nothing_for_user: bool = False
    #: The run ended waiting on the user's answer to its question, which reached them on its own.
    asked: bool = False
    #: How it leaves the task; None when it was cut short of saying so, or replayed.
    record: RunRecord | None = None
    #: The cards of what it did, and the image it made: where the files it made are read from.
    cards: tuple[ToolDataEntry, ...] = ()
    image: ImageData | None = None
    #: URGENT when an event the trigger gate let through quiet hours woke the run.
    message_class: ProactiveMessageClass = ProactiveMessageClass.ROUTINE


class PausedTodoRun(ArqPayload):
    """A task run that ran past its time slot: what the job continuing it picks up."""

    todo_id: str
    user_id: str
    todo_run: TodoRun
    task: str
    conversation_id: str
    #: The work the run is doing, still open in the task's chat.
    task_id: str
    #: The wake that work answers, whose outcome the continuation delivers.
    woke: LoggedEntry
    #: The paused run's stream, whose hold on the chat the continuation takes over.
    paused_stream_id: str
    #: The run's request id: every slot spends one per-request token ceiling.
    root_request_id: str | None
    #: What the user answered the run; a job queued before this was kept has none.
    answered: TypedAnswer | None = None


@dataclass(frozen=True)
class TodoRunRequest:
    """One task run: whose, which run of which task, the brief, and the task's chat it runs in."""

    user: AuthenticatedUser
    todo_run: TodoRun
    task: str
    conversation_id: str
    #: A new run starts from an empty executor thread; an approval resume
    #: continues the thread the parked run left.
    fresh_thread: bool
    #: What the user typed for this work, which may let a call run unasked.
    their_words: TheirWords
    #: The task run the calls are recorded under.
    task_run_id: str
    #: Queues the job that continues a run past its time slot.
    on_paused: Callable[[PausedTodoRun], Awaitable[None]]
    #: Awaited once the chat's executor lock is this run's, so a run that finds
    #: the chat busy never reads as started.
    on_started: Callable[[], Awaitable[object]] | None = None
    #: The paused run this request continues, on its thread and under its work.
    continues: PausedTodoRun | None = None
    #: What they typed to answer this run's question, theirs for as long as this run goes on.
    answered: TypedAnswer | None = None
    #: The task only reads from the user's apps, so its whole run tree does.
    apps_read_only: bool = False
    #: The integrations the run opens holding.
    integration_ids: Sequence[str] = ()


async def run_on_executor(request: TodoRunRequest) -> FinishedTodoRun | None:
    """Run the brief on the executor through to its write-up, and return what it finished as.

    Raises TodoRunFailedError on failure, and TodoRunCancelledError when the user stopped it. A run
    parked on an approval returns None: the run its approval resumes reports it. So does a run
    past its time slot: the job continuing it reports it.
    """
    paused = request.continues
    stream_id = str(uuid4())
    task_id = paused.task_id if paused is not None else str(uuid4())
    conversation_id = request.conversation_id
    user_id = request.user.user_id
    configurable = await _todo_run_configurable(request, stream_id)
    # The wake is the request: the turn that reports the run is booked there too.
    configurable["booked_request_id"] = request_id(
        conversation_id, _wake_entry_id(request.todo_run)
    )
    if paused is not None:
        configurable["root_request_id"] = paused.root_request_id
    paused_lock = None if paused is None else build_lock_value(paused.paused_stream_id, task_id)

    if not await claim_conversation(
        conversation_id, build_lock_value(stream_id, task_id), taking_over=paused_lock
    ):
        raise ExecutorBusyError(
            f"the executor is already running in conversation {conversation_id}"
        )

    if paused is not None and not await paused_work_open(conversation_id, user_id, task_id):
        # A Stop ended the work while it was paused: nothing runs for it.
        await release_lock_if_owned(conversation_id, stream_id, task_id)
        log.set_ns("tracked_todo", continuation_stopped=True)
        raise TodoRunCancelledError(
            f"a Stop ended the paused run in conversation {conversation_id}"
        )
    try:
        woke = paused.woke if paused is not None else await _start_the_run(request, task_id)
    except Exception:
        # No run owns the lock yet, so nothing else would ever release it.
        await release_lock_if_owned(conversation_id, stream_id, task_id)
        raise

    mark_executor_spawned(stream_id)
    run = ExecutorRun.from_configurable(
        configurable,
        identity=RunIdentity(
            stream_id=stream_id,
            conversation_id=conversation_id,
            kind=RunKind.LIVE,
            task_id=task_id,
            user_message_id=None,
            t_dispatch_perf=time.perf_counter(),
            resumes=paused is not None,
        ),
    )
    run_task = spawn_background_task(
        run_executor_background(
            run=replace(run, owner_continues=True), task=request.task, configurable=configurable
        ),
        name=TODO_EXECUTOR_TASK_NAME,
    )
    if await _wait_for_the_run(conversation_id, stream_id, run_task) is RunCut.PAUSED:
        try:
            await request.on_paused(
                PausedTodoRun(
                    todo_id=request.todo_run.todo_id,
                    user_id=user_id,
                    todo_run=request.todo_run,
                    task=request.task,
                    conversation_id=conversation_id,
                    task_id=task_id,
                    woke=woke,
                    paused_stream_id=stream_id,
                    root_request_id=AgentConfigurableView.model_validate(
                        configurable
                    ).root_request_id,
                    answered=request.answered,
                )
            )
        except Exception as e:
            # Nothing else would ever continue it: its work ends, and the job's attempt fails.
            await end_paused_work(conversation_id, user_id, task_id, stream_id)
            raise TodoRunFailedError("the paused run's continuation could not be queued") from e
        return None
    log_port = runtime_ports().log
    try:
        state = await log_port.state(conversation_id, user_id)
    except ConversationNotFoundError:
        # The task was deleted with its chat while the run went: nothing is left to deliver.
        log.set_ns("tracked_todo", chat_deleted=True)
        return None
    if any(work.task_id == task_id for work in state.work):
        log.set_ns("tracked_todo", parked_on_approval=True)
        return None
    outcome = await await_outcome(
        log_port, conversation_id, user_id, woke, BACKGROUND_EXECUTOR_WAIT_TIMEOUT
    )
    return _finished_run(request, task_id, outcome)


async def _start_the_run(request: TodoRunRequest, task_id: str) -> LoggedEntry:
    """Open a new run under the chat's lock: its start hook, a fresh thread when asked, its wake."""
    if request.on_started is not None:
        await request.on_started()
    # Under the lock: no other executor can be writing the threads it drops.
    if request.fresh_thread:
        await _reset_executor_threads(conversation_id=request.conversation_id)
    return await _log_the_wake(request, task_id)


async def _wait_for_the_run(
    conversation_id: str, stream_id: str, run_task: asyncio.Task[RunCut | None]
) -> RunCut | None:
    """Wait out the run's time slot and return how it was cut short, if it was.

    A run still mid-step when the slot ends, or when a deploy stops this process, is cut there,
    as paused: its checkpoint holds every step it finished, and a fresh job resumes from that one.
    """
    try:
        # Shielded so it is marked paused, or stopped, before it is cancelled.
        return await asyncio.wait_for(asyncio.shield(run_task), BACKGROUND_EXECUTOR_WAIT_TIMEOUT)
    except (TimeoutError, asyncio.CancelledError) as ended:
        if isinstance(ended, asyncio.CancelledError) and not shutdown_requested().is_set():
            # Its job is over: a run left going would hold the chat with nobody to report it.
            await _stop_with_the_job(conversation_id, stream_id, run_task)
            raise
        mark_executor_paused(stream_id)
        run_task.cancel()
        await asyncio.wait({run_task})
        return RunCut.PAUSED


async def _stop_with_the_job(
    conversation_id: str, stream_id: str, run_task: asyncio.Task[RunCut | None]
) -> None:
    """Stop the run as a Stop would and wait, bounded, for its finalize to free the chat and log its work.

    The run is cut off even when the stop request fails or stalls. That failure is logged, never
    raised: it would replace the job's cancel, and a shutdown would read as a failed attempt.
    """
    try:
        await asyncio.wait_for(
            stop_stream(conversation_id, stream_id), TODO_RUN_STOP_REQUEST_SECONDS
        )
    except Exception as e:  # the cancel this runs under is the job's real ending
        log.error(
            f"{LogTag.TODO} Could not stop a cancelled todo job's run; cancelling it anyway",
            conversation_id=conversation_id,
            error_type=type(e).__name__,
        )
    finally:
        # Also on a second cancel landing mid-stop.
        run_task.cancel()
        _, still_running = await asyncio.wait({run_task}, timeout=TODO_RUN_STOP_FINALIZE_SECONDS)
        log.set_ns("tracked_todo", stopped_with_job=True, finalize_cut_off=bool(still_running))


def _wake_entry_id(run: TodoRun) -> str:
    return f"todo:{run.run_id}"


async def _log_the_wake(request: TodoRunRequest, task_id: str) -> LoggedEntry:
    """Log the wake in the task's chat, then the run's work as answering it; return the wake."""
    run = request.todo_run
    accepted = await accept(
        runtime_ports(),
        request.conversation_id,
        request.user.user_id,
        TodoWoke(id=_wake_entry_id(run), run=run),
    )
    woke = accepted.appended.logged
    if not await record_work_carried(request.conversation_id, request.user.user_id, task_id, woke):
        raise TodoRunCancelledError(
            f"a Stop in conversation {request.conversation_id} came before the run started"
        )
    return woke


def _finished_run(request: TodoRunRequest, task_id: str, outcome: EntryOutcome) -> FinishedTodoRun:
    """Read what the run's reply settled to; raise when the run was stopped or its work did not finish."""
    run = request.todo_run
    if outcome.settled is None or outcome.settled.outcome is ReplyOutcome.STOPPED:
        raise TodoRunCancelledError(
            f"the user stopped the run in conversation {request.conversation_id}"
        )
    work = next((item for item in outcome.work if item.task_id == task_id), None)
    if work is None or work.outcome is not WorkOutcome.DONE:
        raise TodoRunFailedError(work.report if work is not None else "its work never finished")
    managed = stalled_report(work.report)
    if managed == "":
        raise TodoRunStuckError("the run stalled with no report")
    return FinishedTodoRun(
        run_id=run.run_id,
        todo_id=run.todo_id,
        user_id=request.user.user_id,
        conversation_id=request.conversation_id,
        trigger_type=run.trigger_type,
        # A run that wound down early keeps its own words, never the notice its caller reads.
        result_text=work.report if managed is None else managed,
        write_up=outcome.text,
        reply=outcome.settled.outcome,
        nothing_for_user=work.nothing_for_user,
        asked=work.awaits_decision,
        record=work.record,
        cards=work.tool_data,
        image=work.image,
        message_class=run.message_class,
    )


async def _reset_executor_threads(conversation_id: str) -> None:
    """Drop the executor threads earlier runs and follow-ups left, keeping the chat's own thread."""
    result = await reset_conversation_threads(conversation_id, keep_conversation_thread=True)
    if result is None:
        # No Postgres checkpointer (a dev box): there is no persisted thread to replay.
        log.warning(
            f"{LogTag.TODO} Todo chat executor-thread reset skipped — no checkpointer pool",
            conversation_id=conversation_id,
        )
        return
    log.set_ns(
        "tracked_todo",
        threads_reset=result.reset,
        threads_skipped_inflight=result.skipped_inflight,
    )


async def _todo_run_configurable(request: TodoRunRequest, stream_id: str) -> AgentConfigurable:
    """Build the root configurable the executor inherits, as a comms turn would have."""
    user = request.user
    user_preferences, writing_style = onboarding_preferences(user.onboarding)
    their_words = request.their_words.with_answer(request.answered)
    config = await build_agent_config(
        identity=AgentIdentity(
            conversation_id=request.conversation_id,
            user=agent_user_context(user),
            agent_name="executor_agent",
        ),
        lane=AgentLane(role=AgentRole.EXECUTOR),
        turn=AgentTurn(
            active_task_id=request.todo_run.todo_id,
            execution_mode="background",
            apps_read_only=request.apps_read_only,
            task_run_id=request.task_run_id,
            # These authorize gated calls the way a live turn's words would; the brief is
            # generated and never does.
            user_messages=list(their_words.typed),
            recent_conversation=list(their_words.chat),
            answered=request.answered,
            # Memory recall's query: the generated brief runs 8-20k chars, and recalling on it
            # cost a median 5.2s in prod (an 8K-context reranker) against ~0.6s on a title.
            user_request=request.todo_run.title,
            user_preferences=user_preferences,
            writing_style=writing_style,
        ),
    )
    # Indexed, not read via agent_configurable: this bag is written to.
    configurable = cast(AgentConfigurable, config[CONF])
    configurable["stream_id"] = stream_id
    configurable["integration_ids"] = list(request.integration_ids)
    return configurable
