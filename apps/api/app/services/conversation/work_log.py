"""Background work as conversation log entries: started (fenced on the step's claim), approvals, finished."""

import asyncio
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime

from redis.exceptions import RedisError

from app.agents.core.background.executor_queue import get_lock_holder, parse_lock_value
from app.constants.conversation import (
    WORK_ENDED_KEY_PREFIX,
    WORK_ENDED_MARK_SECONDS,
    WORK_ENDED_TTL_SECONDS,
    WORK_FINISH_SAVE_SECONDS,
    WORK_LOST_REPORT,
    WORK_UNRECORDED_REPORT,
)
from app.db.redis import redis_cache
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.retry import TRANSIENT_STORE_RETRY
from app.models.agent_config import StepTurnRef
from app.models.conversation_log_models import (
    ApprovalDecided,
    ApprovalRequested,
    CancelWork,
    LoggedEntry,
    MadeInApp,
    StepClaim,
    StopBy,
    StopRequested,
    WorkFinished,
    WorkOutcome,
    WorkStarted,
    work_entry_id,
)
from app.models.work_cancel_models import WorkCancelled
from app.services.conversation.log import accept, publish_appended, run_effect
from app.services.conversation.ports import ClaimLost, EntryRejected
from app.services.conversation.reducer import stop_covers
from app.services.conversation.reply_analytics import capture_unanswered_stop, stopped_waking
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.screen import approval_status
from app.services.conversation.work_artifacts import reconcile_artifacts
from shared.py.approvals import ActionResult, ApprovalDecider, ApprovalOutcome, ApprovalStatus
from shared.py.conversation_wire import ImageData, ToolDataEntry
from shared.py.wide_events import log


class WorkNotCancelled(Exception):
    """A Stop was logged but the work it covers could not be cancelled."""


async def record_work_started(
    step: StepTurnRef,
    conversation_id: str,
    user_id: str,
    task_id: str,
    *,
    joins: str | None = None,
    handoff: str | None = None,
) -> bool:
    """Append WorkStarted under the step's claim; False when the log refuses it, so nothing dispatches.

    joins names the live task the work is handed to.
    """
    ports = runtime_ports()
    claim = StepClaim(conversation_id=conversation_id, user_id=user_id, epoch=step["epoch"])
    entry = WorkStarted(
        id=work_entry_id(task_id),
        task_id=task_id,
        cause_through=step["cause_through"],
        cause_from=step["batch_start"],
        answers=tuple(step["answers"]),
        joins=joins,
        handoff=handoff,
    )
    try:
        appended = await ports.log.append_fenced(claim, entry)
    except (ClaimLost, EntryRejected) as refused:
        log.warning(
            "work not started: the conversation log refused its WorkStarted",
            conversation_id=conversation_id,
            task_id=task_id,
            joins=joins,
            reason=type(refused).__name__,
        )
        return False
    await publish_appended(ports.frames, conversation_id, appended)
    return True


@dataclass(frozen=True)
class WorkReport:
    """What finished work hands its reply: the report, the cards and image it showed, what it made, the review's note, its own word, whether its process cut it off."""

    text: str
    tool_data: Sequence[ToolDataEntry] = ()
    made: Sequence[MadeInApp] = ()
    note: str = ""
    nothing_for_user: bool = False
    image: ImageData | None = None
    awaits_decision: bool = False
    interrupted: bool = False
    reconcile_workspace_artifacts: bool = True


async def record_work_finished(
    conversation_id: str,
    user_id: str,
    task_id: str,
    outcome: WorkOutcome,
    report: WorkReport,
    *,
    continued_by_decision: bool = False,
) -> None:
    """Append WorkFinished; its kick wakes the step, which narrates the result and its cards in the task's own reply.

    A finish not built and saved within WORK_FINISH_SAVE_SECONDS, or failing any other way,
    raises marked ended, so the sweep reports it unsaved, never lost with its server.
    """
    ports = runtime_ports()
    try:
        async with asyncio.timeout(WORK_FINISH_SAVE_SECONDS):
            entry = WorkFinished(
                id=f"work:{task_id}:finished",
                task_id=task_id,
                outcome=outcome,
                report=report.text,
                made=tuple(report.made),
                tool_data=(
                    (
                        *report.tool_data,
                        *await reconcile_artifacts(user_id, conversation_id, report.tool_data),
                    )
                    if report.reconcile_workspace_artifacts
                    else tuple(report.tool_data)
                ),
                note=report.note,
                nothing_for_user=report.nothing_for_user,
                image=report.image,
                continued_by_decision=continued_by_decision,
                awaits_decision=report.awaits_decision,
                interrupted=report.interrupted,
            )
            async for attempt in TRANSIENT_STORE_RETRY.copy():
                with attempt:
                    await accept(ports, conversation_id, user_id, entry)
    # Whatever stopped it, this process ended the work: say so, then fail.
    except Exception as unsaved:
        await _mark_ended_unsaved(conversation_id, task_id, unsaved)
        raise


async def _mark_ended_unsaved(conversation_id: str, task_id: str, unsaved: Exception) -> None:
    """Leave the proof that the work's own process ended it, which the sweep reads once its liveness lapses."""
    log.error(
        "work finish not saved",
        conversation_id=conversation_id,
        task_id=task_id,
        error_type=type(unsaved).__name__,
    )
    try:
        async with asyncio.timeout(WORK_ENDED_MARK_SECONDS):
            await redis_cache.client.set(
                _ended_key(conversation_id, task_id), "1", ex=WORK_ENDED_TTL_SECONDS
            )
    except (RedisError, TimeoutError) as unmarked:
        log.error(
            "work finish not marked ended; the sweep will call it lost",
            conversation_id=conversation_id,
            task_id=task_id,
            error_type=type(unmarked).__name__,
        )


async def record_work_lost(conversation_id: str, user_id: str, task_id: str) -> WorkOutcome:
    """End live work no process runs any more, and return how: lost with its server, or failed when its own process ended it unsaved.

    Never under the real result's id, so that result can never be dropped as this entry's duplicate.
    """
    unsaved = await redis_cache.client.exists(_ended_key(conversation_id, task_id))
    outcome, report = (
        (WorkOutcome.FAILED, WORK_UNRECORDED_REPORT)
        if unsaved
        else (WorkOutcome.LOST, WORK_LOST_REPORT)
    )
    entry = WorkFinished(
        id=f"work:{task_id}:lost",
        task_id=task_id,
        outcome=outcome,
        report=report,
        tool_data=await reconcile_artifacts(user_id, conversation_id, ()),
    )
    await accept(runtime_ports(), conversation_id, user_id, entry)
    return outcome


def _ended_key(conversation_id: str, task_id: str) -> str:
    return f"{WORK_ENDED_KEY_PREFIX}{conversation_id}:{task_id}"


async def work_of_run(conversation_id: str, user_id: str, stream_id: str) -> str:
    """Return the task id of the logged live work a run belongs to: its own detached stream, else the executor holding the conversation."""
    state = await runtime_ports().log.state(conversation_id, user_id)
    live = {work.task_id for work in state.work}
    if stream_id in live:
        return stream_id
    holder = await get_lock_holder(conversation_id)
    task_id = parse_lock_value(holder)[1] if holder is not None else None
    if task_id is None or task_id not in live:
        raise LookupError(f"run {stream_id} is no logged work in conversation {conversation_id}")
    return task_id


async def ensure_work_of_run(
    conversation_id: str,
    user_id: str,
    stream_id: str,
    step: StepTurnRef | None,
) -> str:
    """Return the live work id for this run, lazily opening a fenced WorkStarted for direct comms approvals."""
    try:
        return await work_of_run(conversation_id, user_id, stream_id)
    except LookupError:
        if step is None:
            raise
    started = await record_work_started(step, conversation_id, user_id, stream_id)
    if not started:
        raise LookupError(
            f"direct comms run {stream_id} could not open WorkStarted in {conversation_id}"
        )
    return stream_id


@dataclass(frozen=True)
class DecisionTaken:
    """The decision that stands for an approval, and whether it is the one just appended."""

    stands: ApprovalDecided
    taken: bool


async def record_approval_requested(
    conversation_id: str, user_id: str, request: ApprovalRequested
) -> None:
    """Append ApprovalRequested for live work waiting on the user's decision; it is the card."""
    await accept(runtime_ports(), conversation_id, user_id, request)


async def approvals_awaited_by(
    conversation_id: str, user_id: str, task_ids: Collection[str]
) -> list[str]:
    """Return the approvals the conversation's live work with these task ids waits on."""
    state = await runtime_ports().log.state(conversation_id, user_id)
    return sorted(
        approval
        for work in state.work
        if work.task_id in task_ids
        for approval in work.pending_approvals
    )


async def record_approval_decided(
    conversation_id: str,
    user_id: str,
    approval_id: str,
    outcome: ApprovalOutcome,
    decider: ApprovalDecider | None,
    *,
    feedback: str | None = None,
) -> DecisionTaken:
    """Decide the approval in the log, once: the first decision appended stands, every later one reads it back.

    The log is the approval's only truth. Appending releases live work waiting on it.
    """
    entry = ApprovalDecided(
        id=decision_entry_id(approval_id),
        approval_id=approval_id,
        outcome=outcome,
        decider=decider,
        feedback=feedback,
    )
    appended = (await accept(runtime_ports(), conversation_id, user_id, entry)).appended
    stored = appended.logged.entry
    if not isinstance(stored, ApprovalDecided):
        raise TypeError(f"entry {entry.id} holds a {stored.kind}, not a decision")
    return DecisionTaken(stands=stored, taken=not appended.duplicate)


def decision_entry_id(approval_id: str) -> str:
    """Return the id of the entry that decides approval_id; one id, so the log takes one decision."""
    return f"approval:{approval_id}:decided"


async def logged_decision(
    conversation_id: str, user_id: str, approval_id: str
) -> ApprovalDecided | None:
    """Return how the log has the approval ended, with its action's end once logged; None while it is pending."""
    logged = await conversation_log_repository.read_log(
        conversation_id,
        user_id=user_id,
        ids=[decision_entry_id(approval_id), _acted_id(approval_id)],
    )
    decisions = [item.entry for item in logged or () if isinstance(item.entry, ApprovalDecided)]
    acted = [decision for decision in decisions if decision.action is not None]
    return (acted or decisions or [None])[0]


async def stopped_since_decided(conversation_id: str, user_id: str, approval_id: str) -> bool:
    """Return whether a Stop logged after the approval's decision covers it, so the work it would carry on is stopped."""
    decided = await conversation_log_repository.read_log(
        conversation_id, user_id=user_id, ids=[decision_entry_id(approval_id)]
    )
    if not decided:
        return False
    state = await runtime_ports().log.state(conversation_id, user_id)
    return stop_covers(state.stopped_through, decided[0].seq)


async def logged_request(
    conversation_id: str, user_id: str, approval_id: str
) -> ApprovalRequested | None:
    """Return the approval's request as the log asked it; None when the log never did."""
    logged = await conversation_log_repository.read_log(
        conversation_id, user_id=user_id, ids=[f"approval:{approval_id}"]
    )
    requests = [item.entry for item in logged or () if isinstance(item.entry, ApprovalRequested)]
    return requests[0] if requests else None


async def logged_status(
    conversation_id: str, user_id: str, approval_id: str, now: datetime
) -> ApprovalStatus:
    """Return where the approval stands in the log as of now; one the log never asked raises.

    Undecided and no longer waited on by live work, it was let go with its work.
    """
    request = await logged_request(conversation_id, user_id, approval_id)
    if request is None:
        raise LookupError(f"approval {approval_id} was never asked in {conversation_id}")
    waited_on = approval_id in (await runtime_ports().log.state(conversation_id, user_id)).asking
    return approval_status(
        request,
        await logged_decision(conversation_id, user_id, approval_id),
        ended_by=None if waited_on else ApprovalStatus.WITHDRAWN,
        now=now,
    )


def _acted_id(approval_id: str) -> str:
    return f"approval:{approval_id}:acted"


async def record_approved_action_ended(
    conversation_id: str, user_id: str, approval_id: str, action: ActionResult
) -> None:
    """Restate the user's approval with what its action came to, so the card keeps it after a reload."""
    entry = ApprovalDecided(
        id=_acted_id(approval_id),
        approval_id=approval_id,
        outcome=ApprovalOutcome.APPROVED,
        decider=ApprovalDecider.USER,
        action=action,
    )
    await accept(runtime_ports(), conversation_id, user_id, entry)


@dataclass(frozen=True)
class Continuing:
    """Carried work that carries on ended work (WorkStarted.continues): it answers nothing new."""

    task_id: str


async def record_work_carried(
    conversation_id: str,
    user_id: str,
    task_id: str,
    cause: LoggedEntry | Continuing | None = None,
    *,
    detached: bool = False,
    exclusive: bool = False,
) -> bool:
    """Append WorkStarted for work started outside a step, answering a logged cause, else caused by everything logged so far.

    False when a Stop since refuses it, or other work refuses exclusive work, so nothing dispatches; the
    step narrates its WorkFinished unless the work is detached (a subagent, a replay).
    """
    ports = runtime_ports()
    if isinstance(cause, LoggedEntry):
        entry = WorkStarted(
            id=work_entry_id(task_id),
            task_id=task_id,
            cause_through=cause.seq,
            cause_from=cause.seq,
            answers=(cause.entry.id,),
            detached=detached,
            exclusive=exclusive,
        )
    else:
        state = await ports.log.state(conversation_id, user_id)
        entry = WorkStarted(
            id=work_entry_id(task_id),
            task_id=task_id,
            cause_through=state.head,
            cause_from=state.head,
            detached=detached,
            exclusive=exclusive,
            continues=None if cause is None else cause.task_id,
        )
    try:
        await accept(ports, conversation_id, user_id, entry)
    except EntryRejected as refused:
        log.warning(
            "carried work not started: the conversation log refused its WorkStarted",
            conversation_id=conversation_id,
            task_id=task_id,
            reason=refused.reason.value,
        )
        return False
    return True


async def record_gaia_stop(
    step: StepTurnRef, conversation_id: str, user_id: str, stop_id: str
) -> WorkCancelled:
    """Log the comms model's own stop: it covers everything before the inputs it is answering; return what it cancelled."""
    ports = runtime_ports()
    claim = StepClaim(conversation_id=conversation_id, user_id=user_id, epoch=step["epoch"])
    entry = StopRequested(
        id=f"stop:{stop_id}", by=StopBy.GAIA, covers_through=step["batch_start"] - 1
    )
    appended = await ports.log.append_fenced(claim, entry)
    await publish_appended(ports.frames, conversation_id, appended)
    cancelled = WorkCancelled()
    for effect in appended.effects:
        cancelled = await run_effect(ports.effects, conversation_id, user_id, effect) or cancelled
    return cancelled


async def record_user_stop(conversation_id: str, user_id: str, stop_id: str) -> WorkCancelled:
    """Log the user's Stop; its effects preempt the step and cancel the work it covers, which this returns.

    Raises WorkNotCancelled when the cancel failed: once logged, nothing else stops that work.
    """
    ports = runtime_ports()
    accepted = await accept(
        ports, conversation_id, user_id, StopRequested(id=f"stop:{stop_id}", by=StopBy.USER)
    )
    if stopped := stopped_waking(accepted.appended):
        logged = await ports.log.read_after(conversation_id, user_id, min(stopped) - 1)
        capture_unanswered_stop(
            ports.analytics, user_id, conversation_id, accepted.appended, logged
        )
    if any(isinstance(effect, CancelWork) for effect in accepted.failed_effects):
        raise WorkNotCancelled(conversation_id)
    return accepted.cancelled
