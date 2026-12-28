"""Background executor lifecycle: execute → finalize → hand off the queue.

Spawned by the call_executor tool (live runs) or the previous run's finalize
step (queued runs) via asyncio.create_task(). Runs the executor agent graph
with a Redis stream writer for tool events, then finalizes: signals
executor-done so a waiting todo run can read the result; logs the run's end as
WorkFinished, which the conversation step narrates; for queued runs tears down
the session and closes the stream; then hands the busy lock to the next queued
task, or releases it.

The executor:busy Redis key prevents concurrent executor spawns per
conversation. TTL of 30 minutes is a safety net — released explicitly.
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
import time
from typing import NamedTuple
from uuid import uuid4

from app.agents.core.background.executor_capture import (
    session_approval_cards,
)
from app.agents.core.background.executor_channel import (
    ExecutorInbox,
    continues_unread,
    decide_drain,
)
from app.agents.core.background.executor_progress import (
    ProgressRecorder,
    StreamWriter,
    describe_progress,
)
from app.agents.core.background.executor_queue import (
    PreparedQueuedTask,
    break_holder_lock,
    build_lock_value,
    build_run_item,
    finish_while_alive,
    hold_run_alive,
    keep_alive,
    prepare_run_from_item,
    release_lock_if_owned,
)
from app.agents.core.background.run_recovery import (
    count_recovery,
    forget_run,
    lost_run,
    remember_run,
)
from app.agents.core.background.run_stop import stop_requested, stopped_by_user
from app.agents.core.background.session import (
    ExecutorRun,
    RunIdentity,
    executor_paused,
    get_session,
    signal_executor_done,
    teardown_session,
)
from app.agents.core.background.session_writer import make_session_writer
from app.agents.core.outcome_review import NOT_REVIEWED, OutcomeReview, review_state
from app.agents.core.subagents.subagent_runner import (
    SubagentExecutionContext,
    execute_subagent_stream,
    prepare_executor_execution,
    resume_subagent,
    thread_messages,
    thread_state,
    thread_took_task,
)
from app.agents.core.work_made import made_in_apps
from app.agents.prompts.comms_prompts import outcome_delivery_note
from app.constants.agents import NON_WAKING_TAGS, AgentTag, wrap_agent_payload
from app.constants.cache import (
    EXECUTOR_ALIVE_TTL,
    EXECUTOR_CONTINUE_BACKOFF,
    EXECUTOR_TIME_SLOT_SECONDS,
)
from app.constants.chat import INTEGRATION_CONNECTION_CARD
from app.constants.conversation import (
    WORK_INTERRUPTED_REPORT,
    WORK_NOT_CONTINUED_REPORT,
    WORK_STOPPED_BY_GAIA_REPORT,
    WORK_STOPPED_REPORT,
)
from app.constants.executor import (
    CONTINUE_EXECUTOR_RUN_TASK,
    EXECUTOR_CARRY_TASK,
    EXECUTOR_CRASH_MESSAGE,
    EXECUTOR_CRASH_PROGRESS,
    EXECUTOR_ERROR_NO_ANSWER,
    EXECUTOR_ERROR_PREP_FAILED,
)
from app.constants.log_tags import LogTag
from app.core.shutdown_signal import shutdown_requested
from app.db.repositories.conversations import conversation_repository
from app.helpers.agent_helpers import recent_conversation, recent_user_messages
from app.models.agent_models import (
    AgentConfigurable,
    AgentConfigurableView,
    ExecutorRunItem,
    run_analytics_context,
)
from app.models.chat_models import SourceCategory
from app.models.conversation_frame_models import ToolDataEvent
from app.models.conversation_log_models import MadeInApp, WorkOutcome, work_entry_id
from app.models.user_models import AuthenticatedUser
from app.override.langgraph_bigtool.utils import State
from app.services.analytics_service import agent_run_lifecycle
from app.services.browser.live import after_run
from app.services.conversation.request_booking import Booking, booking_of_work, request_id
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.tool_cards import fold_cards
from app.services.conversation.turns_before import turns_before
from app.services.conversation.work_deltas import WorkDeltas, work_cards
from app.services.conversation.work_log import (
    Continuing,
    WorkReport,
    record_work_carried,
    record_work_finished,
)
from app.services.latency_metrics import (
    observe_executor_active,
    observe_executor_e2e,
    observe_executor_queue_wait,
    observe_executor_run_total,
    observe_executor_ttft,
    span,
)
from app.utils.background_tasks import IfCut, spawn_background_task
from app.utils.errors import ConversationNotFoundError
from app.utils.redis_utils import RedisPoolManager
from app.utils.traced import traced
from app.workers.queue import enqueue_worker_job
from shared.py.analytics.catalog.agents import AgentRunStarted
from shared.py.analytics.context import analytics_context
from shared.py.conversation_wire import ToolDataEntry
from shared.py.wide_events import (
    WorkflowContext,
    current_workflow_execution_id,
    get_trace_id,
    log,
    wide_task,
)

#: Task name for a queued executor run. Tests drain by this name to wait out
#: exactly the runs a turn handed off, not every background task in the process.
DETACHED_EXECUTOR_TASK_NAME = "detached-executor-run"


class RunCut(StrEnum):
    """Why a run ended before it finished: a Stop, its process going down, or its time slot ending."""

    STOPPED = "stopped"
    INTERRUPTED = "interrupted"
    #: GAIA's clock, or its process stopping, ended its time slot: its work stays open and a fresh job continues its thread.
    PAUSED = "paused"


@traced("executor_background")
async def run_executor_background(
    run: ExecutorRun,
    task: str,
    configurable: AgentConfigurable,
) -> RunCut | None:
    """Run the executor agent in background and hand its result to delivery; return how it was cut short.

    Never raises: an exception ends the run failed, and comms hears it as the failed WorkFinished's note.
    A run whose time slot ended, or whose process is stopping, is continued by a fresh job, its
    owner's when it has one. Attributed to the turn that started the run tree.
    """
    if run.owner_continues:
        return await _run_until_cut(run, task, configurable)
    task_id = run.task_id or ""
    continuation = _continuation(run, task, configurable)
    # Equivalent under mutation: read only when the run raised, where all but PAUSED mean ended.
    cut: RunCut | None = None  # pragma: no mutate
    try:
        cut = await _run_until_cut(run, task, configurable, kept=continuation)
    finally:
        # Ended, however it did, and its work with it. A crash never gets here.
        if cut is not RunCut.PAUSED:
            await forget_run(run.conversation_id, task_id)
    if cut is RunCut.PAUSED:
        await _continue_in_a_job(run, continuation)
    return cut


async def _run_until_cut(
    run: ExecutorRun,
    task: str,
    configurable: AgentConfigurable,
    *,
    kept: ExecutorRunItem | None = None,
) -> RunCut | None:
    """Run it here; a cancel from this process stopping reads as the pause it is, the work going on in the next one."""
    try:
        if kept is not None:
            await remember_run(run.conversation_id, run.task_id or "", kept)
        with analytics_context(run_analytics_context(configurable)):
            return await _run_executor(run, task, configurable)
    except asyncio.CancelledError:  # NOSONAR python:S7497
        if not shutdown_requested().is_set():
            raise
        return RunCut.PAUSED


def _continuation(run: ExecutorRun, task: str, configurable: AgentConfigurable) -> ExecutorRunItem:
    """Build the item whose job drives the run on: from its checkpoint, or its task when no thread took it."""
    return build_run_item(
        task=task,
        configurable=configurable,
        identity=replace(run.identity, resumes=True),
        workflow_execution_id=run.workflow_execution_id,
        paused_stream_id=run.stream_id,
    )


async def _continue_in_a_job(run: ExecutorRun, continuation: ExecutorRunItem) -> None:
    """Queue the run's continuation, whose job takes over its hold on the chat."""
    try:
        await queue_continuation(run.conversation_id, continuation)
    except Exception as e:  # nothing else would ever continue it, so its work ends here
        log.error(
            f"{LogTag.AGENT} Paused executor run's continuation could not be queued",
            conversation_id=run.conversation_id,
            task_id=run.task_id,
            error_type=type(e).__name__,
        )
        await end_paused_work(
            run.conversation_id, run.user.user_id, run.task_id or "", run.stream_id
        )


async def continue_lost_run(conversation_id: str, task_id: str) -> bool:
    """Queue the continuation of a run whose process died; False when nothing can continue it."""
    item = await lost_run(conversation_id, task_id)
    if item is None:
        return False
    await queue_continuation(conversation_id, item)
    # Counted once it is queued: a queue that is down takes no chance from the run.
    await count_recovery(conversation_id, task_id)
    log.warning(
        f"{LogTag.AGENT} Executor run went down with its process; continuation queued",
        conversation_id=conversation_id,
        task_id=task_id,
    )
    return True


async def paused_work_open(conversation_id: str, user_id: str, task_id: str) -> bool:
    """Return whether a paused run's work is still open, read once its continuation holds the chat.

    A Stop, or the chat's deletion, ends the work in the log: then nothing may run for it.
    Read after the claim, so a Stop landing before it is seen here, and one landing after
    it finds the continuation holding the lock and stops it as any running task.
    """
    try:
        state = await runtime_ports().log.state(conversation_id, user_id)
    except ConversationNotFoundError:
        return False
    return any(work.task_id == task_id for work in state.work)


async def end_paused_work(
    conversation_id: str, user_id: str, task_id: str, paused_stream_id: str | None
) -> None:
    """End a paused run's work that no job will continue, and free the lock it kept for one.

    The work's end is recorded first: with Redis down, the lock lapses on its own TTL.
    """
    await record_work_finished(
        conversation_id,
        user_id,
        task_id,
        WorkOutcome.FAILED,
        WorkReport(WORK_NOT_CONTINUED_REPORT),
    )
    await break_holder_lock(conversation_id, build_lock_value(paused_stream_id, task_id))


async def queue_continuation(conversation_id: str, item: ExecutorRunItem, attempt: int = 0) -> None:
    """Queue the job that continues a paused run on its own thread, under the same work.

    Its work is held alive until the job is due, so the sweep never reads the pause as a lost run.
    """
    delay = EXECUTOR_CONTINUE_BACKOFF[attempt]
    task_id = item.get("task_id") or ""
    await hold_paused_work(conversation_id, task_id, delay)
    pool = await RedisPoolManager.get_pool()
    await enqueue_worker_job(
        pool,
        CONTINUE_EXECUTOR_RUN_TASK,
        conversation_id,
        item,
        attempt,
        _defer_until=datetime.now(UTC) + delay,
    )
    log.set(
        executor={"paused": "its time slot or its process ended", "continuation_attempt": attempt}
    )
    log.info(
        f"{LogTag.AGENT} Executor run paused between two steps; continuation queued",
        conversation_id=conversation_id,
        task_id=task_id,
    )


async def hold_paused_work(conversation_id: str, task_id: str, until_due: timedelta) -> None:
    """Keep a paused run's open work alive until the job continuing it is due to claim it."""
    await hold_run_alive(
        conversation_id,
        build_lock_value(None, task_id),
        ttl_seconds=int(until_due.total_seconds()) + EXECUTOR_ALIVE_TTL,
    )


async def _run_executor(
    run: ExecutorRun,
    task: str,
    configurable: AgentConfigurable,
) -> RunCut | None:
    # This task outlives the spawning request/turn, so it needs its own
    # wide-event boundary or every log.set() (LLM accounting included) is
    # silently discarded. get_trace_id() correlates it back to the dispatcher.
    run_start = time.perf_counter()
    queued = run.queued
    async with wide_task(
        "executor_run",
        trace_id=get_trace_id() or None,
        conversation_id=run.conversation_id,
        stream_id=run.stream_id,
        task_id=run.task_id,
        # Surface the turn came from, carried so auxiliary calls inside this run
        # (handed a bare config) can still name it — without it a web turn is
        # metered as "system", undercounting COGS exactly where it matters most.
        conversation_source=AgentConfigurableView.model_validate(configurable).conversation_source,
        # The workflow run this executor is part of; the workflow task stamped it
        # on ITS boundary, this one is fresh. Without it every model call lands in
        # the ledger with no execution, so "what did this run cost" reads only comms.
        **(
            {
                "workflow": WorkflowContext(
                    id=run.workflow_id, execution_id=run.workflow_execution_id
                )
            }
            if run.workflow_id and run.workflow_execution_id
            else {}
        ),
    ):
        result_text = ""
        result_type = "final"
        # Equivalent under mutation: read only if execute raised, when result_text is
        # still empty and finalize has nothing to deliver either way.
        cut: RunCut | None = None  # pragma: no mutate
        # Equivalent under mutation: read only if execute raised, when result_type is still
        # "final" and finalize's `if ctx` treats any falsy placeholder alike.
        run_ctx: SubagentExecutionContext | None = None  # pragma: no mutate
        queue_wait_ms = _queue_wait_ms(run, run_start, configurable, queued=queued)
        ttft_ms: float | None = None
        active_ms: float | None = None

        # Opened before keep_alive so a lost liveness write is a failed run, not an untracked one.
        with agent_run_lifecycle(
            run.user.user_id, _run_props(run), dedupe=run.analytics_dedupe
        ) as lifecycle:
            alive = await keep_alive(
                run.conversation_id, build_lock_value(run.stream_id, run.task_id or "")
            )
            try:
                try:
                    with span() as elapsed_active:
                        result = await _execute_executor(task, configurable, run)
                except asyncio.CancelledError:
                    # Cut off mid-run: its work ends interrupted, never done with an empty result,
                    # unless it goes on in a later job, as at the end of its time slot or its process.
                    goes_on = executor_paused(run.stream_id) or shutdown_requested().is_set()
                    cut = RunCut.PAUSED if goes_on else RunCut.INTERRUPTED
                    raise
                active_ms = round(elapsed_active() * 1000.0, 2)
                result_text, result_type, run_ctx = result.text, result.type, result.ctx
                cut = _cut_of(result)
                error_type = result.error_type
                ttft_ms = _executor_ttft_ms(run, run_start)
                if ttft_ms is not None:
                    observe_executor_ttft(ttft_ms / 1000.0, queued=queued)
                timing_fields = _timing_fields(queue_wait_ms, ttft_ms, active_ms)
                watch_fields = {
                    key: value
                    for key, value in {
                        "turns": result.turns,
                        "segments": result.segments,
                        "spawns": result.spawns,
                        "checkins": result.checkins,
                        "watch_cut": result.watch_cut,
                    }.items()
                    if value is not None
                }
                log.set(executor={"queued": queued, **timing_fields, **watch_fields})
                run_cancelled = bool(run.stream_id) and await stop_requested(run.stream_id)
                observe_executor_active(
                    active_ms / 1000.0, status=_active_status(result_type, run_cancelled)
                )
                log.info(
                    f"{LogTag.AGENT} Background executor finished",
                    result_type=result_type,
                    task_id=run.task_id,
                    stream_id=run.stream_id,
                )
                lifecycle.queued = queued
                lifecycle.queue_wait_ms = queue_wait_ms
                lifecycle.executor_ttft_ms = ttft_ms
                lifecycle.executor_active_ms = active_ms
                lifecycle.turns = result.turns
                lifecycle.segments = result.segments
                lifecycle.spawns = result.spawns
                lifecycle.checkins = result.checkins
                lifecycle.watch_cut = result.watch_cut
                if result_type == "error":
                    lifecycle.failure_reason = error_type
            finally:
                await finish_while_alive(
                    alive, _finalize_executor_run(run, result_text, result_type, run_ctx, cut=cut)
                )
    return cut


def _run_props(run: ExecutorRun) -> AgentRunStarted:
    """Build the start event; its props are the ones the terminal event carries too."""
    return AgentRunStarted(
        agent="executor",
        mode="background",
        conversation_id=run.conversation_id,
        task_id=run.task_id or None,
    )


def _timing_fields(
    queue_wait_ms: float | None, ttft_ms: float | None, active_ms: float | None
) -> dict[str, float]:
    """Collect the measured executor timings, omitting spans that never happened."""
    fields: dict[str, float] = {}
    if queue_wait_ms is not None:
        fields["queue_wait_ms"] = queue_wait_ms
    if ttft_ms is not None:
        fields["executor_ttft_ms"] = ttft_ms
    if active_ms is not None:
        fields["executor_active_ms"] = active_ms
    return fields


def _queue_wait_ms(
    run: ExecutorRun, run_start: float, configurable: AgentConfigurable, *, queued: bool
) -> float | None:
    """Observe dispatch-to-start queue wait, or None without a usable stamp.

    A queued run can survive a restart inside its 1h TTL, mixing monotonic
    epochs — a negative delta is garbage, not a measurement.
    """
    if run.t_dispatch_perf is None:
        return None
    queue_wait_s = run_start - run.t_dispatch_perf
    if queue_wait_s < 0.0:
        return None
    observe_executor_queue_wait(
        queue_wait_s,
        source=str(configurable.get("conversation_source") or "unknown"),
        queued=queued,
    )
    return round(queue_wait_s * 1000.0, 2)


def _active_status(result_type: str, cancelled: bool) -> str:
    """Label the active span with the same statuses finalize records."""
    if result_type == "error":
        return "error"
    return "cancelled" if cancelled else "success"


def _executor_ttft_ms(run: ExecutorRun, run_start: float) -> float | None:
    """First executor frame minus dispatch (or run start without a stamp).

    None when no frame was written, or the delta is negative (mixed
    monotonic epochs across a restart) — missing beats zero-filled.
    """
    session = get_session(run.stream_id)
    first_frame = session.executor_first_frame_perf if session is not None else None
    if first_frame is None:
        return None
    base = run.t_dispatch_perf if run.t_dispatch_perf is not None else run_start
    ttft_ms = round((first_frame - base) * 1000.0, 2)
    return ttft_ms if ttft_ms >= 0.0 else None


class _ExecutorResult(NamedTuple):
    """One executor run's terminal shape.

    ctx is the prepared execution context, kept so finalize
    can read the thread this run wrote; None when preparation itself failed, in
    which case no model call happened and nothing was committed. error_type is
    the cause of an error result, reported as the run's failure reason. stopped
    is True when the user's Stop cut the graph off before it finished.
    """

    text: str
    type: str
    ctx: SubagentExecutionContext | None = None
    error_type: str | None = None
    stopped: bool = False
    #: True when its time slot ended between two steps.
    paused: bool = False
    #: Run-watcher counters for the run analytics terminal event.
    turns: int | None = None
    segments: int | None = None
    spawns: int | None = None
    checkins: int | None = None
    watch_cut: str | None = None


def _cut_of(result: _ExecutorResult) -> RunCut | None:
    if result.paused:
        return RunCut.PAUSED
    return RunCut.STOPPED if result.stopped else None


def _crash_text(progress: ProgressRecorder) -> str:
    """Say a run died, and how far it got when it had begun."""
    steps = describe_progress(progress.so_far)
    if not steps:
        return EXECUTOR_CRASH_MESSAGE
    return EXECUTOR_CRASH_MESSAGE + EXECUTOR_CRASH_PROGRESS.format(steps=steps)


async def _execute_executor(
    task: str,
    configurable: AgentConfigurable,
    run: ExecutorRun,
) -> _ExecutorResult:
    """Run the executor agent graph once. Never raises on error.

    Errors return as _ExecutorResult(text, "error"). Tool events stream to the
    session's collector via make_session_writer. The executor inherits comms'
    model/provider/reasoning from configurable (free -> Gemini, paid -> MiniMax M3).
    """
    ctx: SubagentExecutionContext | None = None
    stream_id = run.stream_id
    progress = ProgressRecorder(run.conversation_id, build_lock_value(stream_id, run.task_id or ""))
    try:
        with span() as elapsed_prep:
            ctx, error = await prepare_executor_execution(
                task=task,
                configurable=configurable,
                stream_id=stream_id,
            )
        log.set(executor={"prep_ms": round(elapsed_prep() * 1000.0, 2)})
        if error or ctx is None:
            log.error(f"{LogTag.AGENT} Executor prep failed", error=error)
            return _ExecutorResult(
                error or "Executor agent not available",
                "error",
                error_type=EXECUTOR_ERROR_PREP_FAILED,
            )
        # Equivalent under mutation: build_agent_config always sets "configurable".
        run_configurable = ctx.config.setdefault("configurable", {})  # pragma: no mutate
        if message_id := run.render_message_id:
            ctx.configurable["bot_message_id"] = message_id
            run_configurable["bot_message_id"] = message_id
        ctx.slot_ends_at = time.monotonic() + EXECUTOR_TIME_SLOT_SECONDS
        ctx.slot_ends_with_process = True
        if run.task_id:
            run_configurable["executor_task_id"] = run.task_id
        if run.resumes and await thread_took_task(ctx, run.task_id):
            ctx = resume_subagent(ctx)
        writer, drain_deltas = _stream_writer(run)
        try:
            outcome = await execute_subagent_stream(ctx=ctx, stream_writer=progress.wrap(writer))
        finally:
            # Before finalize deletes the record.
            await progress.settle()
            # The task's live cards reach the stream before its WorkFinished.
            await drain_deltas()
        if not outcome.answered and not outcome.stopped:
            # Nothing reported means nothing confirmed: the worst case, never "done".
            log.error(f"{LogTag.AGENT} Executor ended without an answer", stream_id=stream_id)
            return _ExecutorResult(
                _crash_text(progress), "error", ctx=ctx, error_type=EXECUTOR_ERROR_NO_ANSWER
            )
        return _ExecutorResult(
            outcome.text,
            "final",
            ctx=ctx,
            stopped=outcome.stopped,
            paused=outcome.paused,
            turns=outcome.turns,
            segments=outcome.segments,
            spawns=outcome.spawns,
            checkins=outcome.checkins,
            watch_cut=outcome.watch_cut,
        )
    except Exception as e:
        # The raw exception is for the log, never for comms: a bare string (often
        # empty) is not a story, so comms invented one and offered to re-run work
        # that may have half-landed. Say what happened and ask instead.
        log.error(f"{LogTag.AGENT} Executor run failed", stream_id=stream_id, error=str(e))
        return _ExecutorResult(_crash_text(progress), "error", ctx=ctx, error_type=type(e).__name__)


async def _nothing_to_drain() -> None:
    return None


def _stream_writer(run: ExecutorRun) -> tuple[StreamWriter, Callable[[], Awaitable[None]]]:
    """Return the run's stream writer and what drains it; a step-dispatched run also publishes its cards."""
    writer = make_session_writer(run.stream_id)
    if not run.task_id:
        return writer, _nothing_to_drain
    deltas = WorkDeltas(run.conversation_id, run.task_id)
    return deltas.wrap(writer), deltas.drain


@dataclass(frozen=True)
class TerminalOutcome:
    """The terminal facts of one executor run, as _close_executor_run snapshotted them."""

    result_text: str
    result_type: str
    was_cancelled: bool
    approval_cards: tuple[ToolDataEntry, ...] = ()
    review: OutcomeReview = NOT_REVIEWED
    # A decision on its approval waits unread in the inbox: the run that carries it reports.
    decision_waits: bool = False
    made: tuple[MadeInApp, ...] = ()


async def _finalize_executor_run(
    run: ExecutorRun,
    result_text: str,
    result_type: str,
    ctx: SubagentExecutionContext | None = None,
    *,
    cut: RunCut | None = None,
) -> None:
    """Post-run cleanup, in order: signal done → free the lock → deliver → hand it on.

    The hand-on runs however the steps before it end, so a failed or cancelled save never
    strands work that landed after the last model call; their error still propagates.
    """
    try:
        await _settle_executor_run(run, result_text, result_type, ctx, cut=cut)
    finally:
        # A paused run's continuation drains what landed meanwhile, on the same thread.
        if cut is not RunCut.PAUSED:
            await _hand_on_pending_work(run, result_type, ctx)


async def _settle_executor_run(
    run: ExecutorRun,
    result_text: str,
    result_type: str,
    ctx: SubagentExecutionContext | None,
    *,
    cut: RunCut | None,
) -> None:
    """Signal the run done, free its lock, then record how it ended.

    A Stop discards only what it cut short: a run that finished its answer before
    the cancel landed (no cut, a final result) is delivered whatever the flag says.
    """
    try:
        was_cancelled, outcome = await _close_executor_run(
            run, result_text, result_type, ctx, cut=cut
        )
    finally:
        if cut is RunCut.PAUSED:
            # Kept for the continuation, so no other run advances the paused thread meanwhile.
            teardown_session(run.stream_id)
        else:
            await _release_executor_lock(run)

    if outcome.decision_waits:
        # Started first, so the log shows this work taken over and only the carry run reports.
        await _carry_pending_into_new_run(run, ctx)
    # Before the log: a browser the run's end releases shows its result card in the work's reply.
    # A release that fails still lets the work be logged finished; its error propagates after.
    try:
        # A paused run has not ended: its browser stays for the run that continues it.
        if cut is not RunCut.PAUSED:
            await after_run(
                run.conversation_id,
                run.user.user_id,
                run.task_id,
                _work_outcome(outcome, cut=cut),
                waits_on_user=outcome.review.asked is not None or bool(outcome.approval_cards),
            )
    finally:
        await _log_work_finished(run, outcome, cut=cut)

    end_status = "cancelled" if was_cancelled else "success"
    if result_type == "error":
        end_status = "error"
    queued = run.queued
    if run.t_dispatch_perf is not None:
        e2e_s = time.perf_counter() - run.t_dispatch_perf
        if e2e_s >= 0.0:  # mixed-epoch guard, same as queue wait above
            observe_executor_e2e(e2e_s, status=end_status, queued=queued)
    observe_executor_run_total(status=end_status, queued=queued)


async def _close_executor_run(
    run: ExecutorRun,
    result_text: str,
    result_type: str,
    ctx: SubagentExecutionContext | None,
    *,
    cut: RunCut | None,
) -> tuple[bool, TerminalOutcome]:
    """Snapshot the run's terminal facts and signal its stream done."""
    finished = result_type == "final" and cut is None
    was_cancelled = bool(run.stream_id) and not finished and await stop_requested(run.stream_id)

    # Snapshot the approval cards BEFORE signalling done: a waiting todo run tears the
    # session down the moment done_event fires.
    approval_cards = session_approval_cards(run.stream_id)

    # Signal SSE consumer that tool events are done so it can drain the session
    # into the comms ack and publish [DONE]. Comms re-narration runs in parallel.
    signal_executor_done(
        run.stream_id,
        failed=result_type == "error",
        reason=result_text if result_type == "error" else None,
    )

    reading = (
        await _review_outcome(run, ctx) if ctx is not None and result_type == "final" else _NOT_READ
    )
    return was_cancelled, TerminalOutcome(
        result_text=result_text,
        result_type=result_type,
        was_cancelled=was_cancelled,
        approval_cards=approval_cards,
        review=reading.review,
        decision_waits=reading.decision_waits,
        made=reading.made,
    )


async def _release_executor_lock(run: ExecutorRun) -> None:
    """Free the busy lock before delivery, or comms keeps reading the run as still running.

    Ownership-checked. A failure here is logged, not raised: the lock's TTL frees it later.
    """
    try:
        await release_lock_if_owned(run.conversation_id, run.stream_id, run.task_id)
        teardown_session(run.stream_id)
    except Exception as e:
        log.error(
            f"{LogTag.AGENT} Executor finalize lock release / stream close failed",
            stream_id=run.stream_id,
            task_id=run.task_id,
            error=str(e),
        )


async def _hand_on_pending_work(
    run: ExecutorRun, result_type: str, ctx: SubagentExecutionContext | None
) -> None:
    """Carry work that landed after the run's last model call into a fresh run, on every terminal path.

    Cancelled included: a Stop targets the running task, not later work.
    """
    # Failed before it had a context: carried work would fail setup identically, forever.
    if result_type == "error" and ctx is None:
        log.warning(
            f"{LogTag.AGENT} Executor setup failed; pending work left for the next run",
            conversation_id=run.conversation_id,
            task_id=run.task_id,
        )
        return
    await _carry_pending_into_new_run(run, ctx)


class _RunReading(NamedTuple):
    """What finalize reads from a run's thread: its reviewed outcome, a waiting decision, what it made."""

    review: OutcomeReview
    decision_waits: bool
    made: tuple[MadeInApp, ...]


_NOT_READ = _RunReading(NOT_REVIEWED, False, ())


async def _review_outcome(run: ExecutorRun, ctx: SubagentExecutionContext) -> _RunReading:
    """Check the run's declared outcome against its calls, whether an unread decision waits, and what it made.

    These are additions to the result, so a reading that cannot run is dropped, never the result.
    """
    task_id = run.task_id
    try:
        state: State = await thread_state(ctx)
        review = review_state(state)
        inbox = await ExecutorInbox(run.conversation_id).read()
        waits = task_id is not None and continues_unread(inbox, state.get("messages", []), task_id)
    except Exception:  # checkpointer and Redis reads; the result still delivers without them
        log.error(f"{LogTag.AGENT} Executor outcome review failed")
        return _NOT_READ
    log.set(
        executor={
            "outcome": review.declared.value if review.declared else None,
            "outcome_verified": review.verified,
            "asked": review.asked is not None,
        }
    )
    if review.problem:
        log.warning(f"{LogTag.AGENT} Executor outcome not verified", problem=review.problem)
    return _RunReading(review, waits, await _read_made(run, state))


async def _read_made(run: ExecutorRun, state: State) -> tuple[MadeInApp, ...]:
    """Read what the run made in the user's apps; a reading that fails leaves the report as the model wrote it."""
    try:
        made = await made_in_apps(run.user.user_id, state)
    except Exception as e:  # tool resolution and the read-only classifier's model call
        log.error(
            f"{LogTag.AGENT} Could not read what the executor run made",
            error_type=type(e).__name__,
            error=str(e),
        )
        return ()
    log.set(executor={"made_in_apps": len(made)})
    return made


async def _cut_report(run: ExecutorRun, cut: RunCut | None) -> str:
    """Say why the work ended unfinished; it names the user only when their own Stop did it."""
    if cut is RunCut.INTERRUPTED:
        return WORK_INTERRUPTED_REPORT
    if await stopped_by_user(run.stream_id):
        return WORK_STOPPED_REPORT
    return WORK_STOPPED_BY_GAIA_REPORT


def _work_outcome(outcome: TerminalOutcome, *, cut: RunCut | None) -> WorkOutcome:
    """Name how the run ended for the conversation log."""
    if outcome.was_cancelled or cut is not None:
        return WorkOutcome.CANCELLED
    if outcome.result_type == "error":
        return WorkOutcome.FAILED
    return WorkOutcome.DONE


def _asks_with_connect_card(
    run: ExecutorRun, review: OutcomeReview, cards: Sequence[ToolDataEntry]
) -> bool:
    """Return whether the run ended asking the user to connect, on a card the app shows them.

    A chat app has no card: its reply carries the connect link, so it still speaks.
    """
    return (
        review.asked is not None
        and run.source_category is SourceCategory.UI
        and any(card["tool_name"] == INTEGRATION_CONNECTION_CARD for card in cards)
    )


async def _log_work_finished(
    run: ExecutorRun, outcome: TerminalOutcome, *, cut: RunCut | None
) -> None:
    """Log the run's end once its busy lock is free; the step narrates it in the task's reply.

    A paused run has not ended: its work stays open for the run that continues it.
    """
    if not run.task_id or cut is RunCut.PAUSED:
        return
    review = outcome.review
    ended_as = _work_outcome(outcome, cut=cut)
    # The work's own record, so a run resumed in another process keeps every card it showed.
    published = await work_cards(run.conversation_id, [run.task_id])
    cards = fold_cards(
        (ToolDataEvent(tool_data=card) for card in outcome.approval_cards),
        seed=published.tool_data,
    )
    try:
        await record_work_finished(
            run.conversation_id,
            run.user.user_id,
            run.task_id,
            ended_as,
            WorkReport(
                await _cut_report(run, cut)
                if ended_as is WorkOutcome.CANCELLED
                else outcome.result_text,
                cards.tool_data,
                outcome.made,
                note=outcome_delivery_note(
                    review.declared, review.problem, asked=review.asked is not None
                ),
                nothing_for_user=review.nothing_for_user,
                image=published.image,
                awaits_decision=review.asked is not None,
                asked_by_card=_asks_with_connect_card(run, review, cards.tool_data),
                interrupted=cut is RunCut.INTERRUPTED,
            ),
            continued_by_decision=run.active_todo_id is None and run.workflow_execution_id is None,
        )
    except ConversationNotFoundError:
        # The user deleted the conversation while its work ran: the result has nowhere to land.
        log.info(
            "work finished after its conversation was deleted",
            conversation_id=run.conversation_id,
            task_id=run.task_id,
        )


def _spawn_detached_run(prepared: PreparedQueuedTask, conversation_id: str) -> None:
    """Spawn a run that owns its own stream, as a GC-tracked background task."""
    spawn_background_task(
        run_executor_background(
            run=prepared.run,
            task=prepared.task,
            configurable=prepared.configurable,
        ),
        name=DETACHED_EXECUTOR_TASK_NAME,
        if_cut=IfCut.GOES_ON,
    )

    log.info(
        f"{LogTag.AGENT} Detached executor run spawned",
        task_id=prepared.run.task_id,
        conversation_id=conversation_id,
        stream_id=prepared.run.stream_id,
    )


async def deliver_to_executor(
    conversation_id: str,
    user: AuthenticatedUser,
    task: str,
    *,
    tag: AgentTag | None = None,
    workflow_execution_id: str | None = None,
    continues: str | None = None,
) -> None:
    """Give the executor work from outside a comms turn, framed by its tag.

    A live run absorbs it through its inbox, an idle one gets a run started for it;
    never a second parallel answer. The claim inside _start_executor_run decides, a
    dead holder's lock reclaimed; a run it starts shows as continues' work.
    """
    if await _start_executor_run(
        conversation_id,
        user,
        task if tag is None else wrap_agent_payload(tag, task),
        workflow_execution_id=workflow_execution_id,
        continues=continues,
    ):
        return
    await leave_for_executor(
        conversation_id,
        user,
        task,
        tag=tag,
        workflow_execution_id=workflow_execution_id,
        continues=continues,
    )


async def leave_for_executor(
    conversation_id: str,
    user: AuthenticatedUser,
    task: str,
    *,
    tag: AgentTag | None = None,
    workflow_execution_id: str | None = None,
    continues: str | None = None,
) -> None:
    """Put work in the executor's inbox, whoever holds the conversation, and wake a run to read it.

    For work a run that dies before its first step must not lose: it stays in the inbox
    until a thread holds it.
    """
    await ExecutorInbox(conversation_id).append(str(uuid4()), task, tag, continues=continues)
    log.info(
        f"{LogTag.AGENT} Work handed to the live executor run",
        conversation_id=conversation_id,
    )
    await wake_executor_for_inbox(
        conversation_id,
        user,
        workflow_execution_id=workflow_execution_id,
        continues=continues,
    )


async def wake_executor_for_inbox(
    conversation_id: str,
    user: AuthenticatedUser,
    *,
    workflow_execution_id: str | None = None,
    continues: str | None = None,
) -> None:
    """Start a run to read work already in the inbox when no live run will drain it.

    Checked after the append: only a free lock needs a rescue, and the rescue
    carries EXECUTOR_CARRY_TASK because the entry already holds the real work.
    The claim reclaims a lock whose run died with its process.
    """
    if await _start_executor_run(
        conversation_id,
        user,
        EXECUTOR_CARRY_TASK,
        workflow_execution_id=workflow_execution_id,
        continues=continues,
    ):
        log.info(
            f"{LogTag.AGENT} Work landed with no live run; started a carry run",
            conversation_id=conversation_id,
        )


async def _prepare_executor_run(
    conversation_id: str,
    user: AuthenticatedUser,
    task: str,
    task_id: str,
    *,
    workflow_execution_id: str | None = None,
    continues: str | None = None,
) -> PreparedQueuedTask | None:
    """Claim the conversation and materialize a detached run for the task, its work on the log.

    Built from the user alone, never a caller's configurable; a chat run adds its conversation's
    surface and the user's recent turns, so auto mode can ground its calls; a workflow's run never.
    Its calls are booked under what asked for the work it continues, else as a request of its own.
    None means another run holds the conversation (or Redis is down).
    """
    configurable: AgentConfigurable = {
        "user_id": user.user_id,
        "email": user.email or "",
        "user_name": user.name or "",
        "user_timezone": user.timezone,
        "thread_id": conversation_id,
        "execution_mode": "interactive",
    }
    # The run's owner as build_run_item records it: a wake from inside a workflow carries no
    # id, yet the run is the workflow's, and a workflow's run never borrows the chat's words.
    workflow_execution_id = workflow_execution_id or current_workflow_execution_id()
    booked = (
        Booking(request_id(conversation_id, work_entry_id(task_id)))
        if continues is None
        else await booking_of_work(conversation_id, user.user_id, continues)
    )
    configurable["booked_request_id"] = booked.request_id
    if booked.job is not None:
        configurable["job"] = booked.job
    if workflow_execution_id is None:
        # What a live run inherits from comms; metering books a run without it as "system".
        source = await conversation_repository.get_source(conversation_id, user_id=user.user_id)
        configurable["conversation_source"] = source.value if source is not None else None
        # A conversation an app opened carries its asks: work it starts here is held as theirs is.
        if grant_id := await conversation_repository.connected_app_grant_id(
            conversation_id, user_id=user.user_id
        ):
            configurable["connected_app_grant_id"] = grant_id
        if temporary := await conversation_repository.temporary_kind(
            conversation_id, user_id=user.user_id
        ):
            configurable["temporary"] = temporary
        conversation_log = runtime_ports().log
        head = (await conversation_log.state(conversation_id, user.user_id)).head
        before = await turns_before(conversation_log, conversation_id, user.user_id, head + 1)
        configurable["user_messages"] = recent_user_messages(before, [])
        configurable["recent_conversation"] = recent_conversation(before, [])
    # Equivalent under mutation: prepare_run_from_item claims the conversation it is
    # handed, never this item's copy, and the item is never stored.
    identity = RunIdentity(  # pragma: no mutate
        conversation_id=conversation_id,
        task_id=task_id,
        user_message_id=None,
    )
    return await prepare_run_from_item(
        conversation_id,
        build_run_item(
            task=task,
            configurable=configurable,
            identity=identity,
            workflow_execution_id=workflow_execution_id,
        ),
    )


async def _start_executor_run(
    conversation_id: str,
    user: AuthenticatedUser,
    task: str,
    *,
    workflow_execution_id: str | None = None,
    continues: str | None = None,
) -> bool:
    """Materialize, log and spawn a detached run for the task. Returns whether it started.

    Logged once the conversation is claimed, so the step narrates its end and a Stop cancels it.
    """
    task_id = str(uuid4())
    prepared = await _prepare_executor_run(
        conversation_id,
        user,
        task,
        task_id,
        workflow_execution_id=workflow_execution_id,
        continues=continues,
    )
    if prepared is None:
        return False
    carries_on = None if continues is None else Continuing(continues)
    if not await record_work_carried(conversation_id, user.user_id, task_id, carries_on):
        await release_lock_if_owned(conversation_id, prepared.run.stream_id, task_id)
        teardown_session(prepared.run.stream_id)
        return False
    if shutdown_requested().is_set():
        # The next process runs it from the start: this one could be cut off before its first step.
        run = prepared.run
        await _continue_in_a_job(run, _continuation(run, prepared.task, prepared.configurable))
        teardown_session(prepared.run.stream_id)
        return True
    # Equivalent under mutation: the spawn reads conversation_id only for its log.info.
    _spawn_detached_run(prepared, conversation_id)  # pragma: no mutate
    return True


async def _carry_pending_into_new_run(
    run: ExecutorRun, ctx: SubagentExecutionContext | None
) -> None:
    """Start a run for work this one finished too early to absorb.

    Absorbed is read off the thread, not a marker: an entry injected on a model
    call that then FAILED was never committed. Only WORK starts a run — a bare
    stop notice stays pending for the next run's drain instead of spawning one.
    """
    try:
        inbox = ExecutorInbox(run.conversation_id)
        pending = await inbox.read()
        if not pending:
            return
        drain = decide_drain(pending, await thread_messages(ctx) if ctx else [])
        for entry in drain.retire:
            await inbox.retire(entry)
        carry = drain.inject
        if all(entry.tag in NON_WAKING_TAGS for entry in carry):
            return

        # Leave the carried entries in the inbox: the new run's drain hook injects
        # each (framed with its INBOX_ENTRY_ID) and retires it only once committed —
        # the crash-safe path. Concatenating + retiring here first lost work on a crash.
        started = await _start_executor_run(
            run.conversation_id,
            run.user,
            EXECUTOR_CARRY_TASK,
            workflow_execution_id=run.workflow_execution_id,
            continues=run.task_id,
        )
        # Equivalent under mutation: the branch guards only a log.info.
        if not started:  # pragma: no mutate
            log.info(
                f"{LogTag.AGENT} Pending work left for the run that holds the conversation",
                conversation_id=run.conversation_id,
                pending=len(carry),
            )
    except Exception as e:  # a failed carry must not break finalize
        log.error(
            f"{LogTag.AGENT} Could not carry pending work into a new run",
            conversation_id=run.conversation_id,
            error_type=type(e).__name__,
        )
