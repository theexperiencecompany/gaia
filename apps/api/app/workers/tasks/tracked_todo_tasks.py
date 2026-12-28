"""
ARQ worker tasks for executing scheduled tracked todos.

Handles:
- Acquiring Redis locks to prevent double-execution
- Retry logic with exponential backoff
- Agent execution from the todo's canvas, activity and references
- Recurrence scheduling (re-enqueue after success)
- Safety-net cron for orphaned todos
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from functools import partial
import random
from typing import NamedTuple, cast
from uuid import uuid4

from arq import Retry
from arq.connections import ArqRedis

from app.agents.core.background.executor_runner import end_paused_work
from app.agents.core.background.todo_run import (
    ExecutorBusyError,
    PausedTodoRun,
    TodoRunCancelledError,
    TodoRunRequest,
    hand_paused_run_to_job,
    run_todo_on_executor,
)
from app.agents.core.background.todo_run_delivery import (
    FinishedTodoRun,
    finish_todo_run,
    hand_unfinished_run_to_job,
    report_unfinished_run,
)
from app.agents.prompts.wait_prompts import question_answered_brief
from app.api.v1.middleware.tiered_rate_limiter import CostBudgetExceededException
from app.config.rate_limits import PRIMARY_METERED_FEATURE
from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.notifications import NotificationKind, ProactiveMessageClass
from app.constants.todos import (
    EXECUTE_TRACKED_TODO_TASK,
    FAILED_LABEL,
    LOCK_DEFER_BACKOFF,
    LOCK_TTL_SECONDS,
    MAX_RETRY_ATTEMPTS,
    PAUSED_RUN_RECHECK,
    RETRY_BACKOFF,
    RUN_LOCK_KEY,
    SUBSCRIPTION_EXPIRED_TRIGGER,
    TODO_RUN_FINISH_MAX_TRIES,
    TODO_RUN_FINISH_RETRY_DELAY,
    TODO_SCHEDULE_FIRE_GRACE,
    TRIGGER_TODO_FEATURE_KEY,
    RunSkipReason,
    TodoActivityEvent,
    TodoWakeKind,
    WaitingOn,
)
from app.constants.user_activity import ActivityStatus
from app.constants.waits import QUESTION_ANSWERED_TRIGGER, QUESTION_TTL, WaiterKind
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.todos import todo_repository
from app.db.unit_of_work import unit_of_work
from app.decorators import enforce_cost_budget
from app.decorators.entitlements import capture_paywall_block, is_paid
from app.models.conversation_log_models import TodoRun
from app.models.notification.details_models import TodoFailedNotification
from app.models.notification.notification_models import (
    NotificationSourceEnum,
    NotificationType,
    notification_id,
)
from app.models.scheduler_models import DeactivationReason
from app.models.tell_models import RunAfter, RunBlock, RunNotDone, RunSubject, Tell
from app.models.todo_models import ExternalRefSource, TodoDocument, TodoUpdate
from app.models.todo_wake_models import TodoRunWake
from app.models.trigger_subscription_models import SubscriptionExpiredPayload, TriggerOrigin
from app.models.typed_answer import TypedAnswer
from app.models.user_models import AuthenticatedUser
from app.models.wait_models import QuestionAnsweredPayload, WaitDocument
from app.models.workflow_models import TriggerType
from app.services.account_deletion.lock import is_being_deleted
from app.services.analytics_service import capture
from app.services.conversation.tell_queue import tell_user
from app.services.conversation.work_log import logged_decision
from app.services.conversation_service import get_or_create_todo_conversation
from app.services.hil.errors import ApprovalRequestNotFoundError
from app.services.hil.their_words import words_for_todo
from app.services.hil.ticket import approval_ticket
from app.services.integrations.user_integrations import get_connected_integration_ids
from app.services.question_service import open_question_of
from app.services.quiet_hours import get_quiet_hours, message_class
from app.services.todo_activity import ActivityFacts, record_todo_activity
from app.services.todos.inbox_desk import with_desk_notes
from app.services.todos.open_state import (
    next_occurrence,
    parked_check_at,
    spread_offset,
)
from app.services.todos.thread_expiry import has_expired
from app.services.todos.todo_notifications import todo_link
from app.services.todos.tracked_lifecycle import schedule_execution
from app.services.tracked_todo_service import tracked_todo_service
from app.services.triggers.subscription_service import teardown_subscriptions
from app.services.triggers.todo_trigger_window import (
    buffer_todo_trigger_event,
    drain_todo_trigger_events,
    held_todo_trigger_events,
    hold_trigger_event_while_paused,
    open_trigger_window,
    reschedule_todo_trigger_drain,
    stretch_trigger_window,
    trigger_window,
    trigger_window_end,
)
from app.services.triggers.trigger_gate import GateHold, quiet_hours_hold
from app.services.usage_heads_up import notify_tracked_todos_paused
from app.services.user_activity.status import activity_status_of
from app.utils.auth_utils import require_owner
from app.utils.errors import OwnerNotFoundError
from app.utils.occurrence import occurrence_stamp, parse_occurrence_stamp
from app.utils.redis_utils import RedisPoolManager
from app.utils.timezone import Timezone
from app.utils.trigger_utils import get_integration_for_trigger
from app.workers.queue import enqueue_worker_job
from app.workers.task_envelope import ArqJobContext
from app.workers.tasks.todo_run_context import collect_run_context
from app.workers.tasks.todo_run_prompt import build_execution_prompt
from app.workers.tasks.todo_run_settle import Settlement, settle
from shared.py.analytics import UserId
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.catalog.todos import TodosOpenStateRepaired
from shared.py.analytics.context import (
    analytics_context,
    current_analytics_context,
    worker_context,
)
from shared.py.wide_events import log

#: The surface a paywalled tracked-todo run is attributed to in the funnel.
PAYWALL_FEATURE_TRACKED_TODO = "tracked_todo"


async def _load_user_with_tz(user_id: str) -> tuple[AuthenticatedUser, Timezone]:
    """Fetch the owner once and resolve their home timezone; OwnerNotFoundError when there is no owner.

    A stored ±HH:MM offset resolves like an IANA name; an unset zone is UTC.
    """
    # The full context: narrowing to the fields read here would drop
    # onboarding, which the run's context needs.
    user_data = await require_owner(user_id)
    return user_data, Timezone.parse_strict(user_data.timezone)


async def _retire_ownerless_todo(doc: TodoDocument) -> str:
    """Archive a todo whose owner is not a user, then clear its schedule so it never fires again.

    A failed archive raises with the schedule kept, so the next fire retries the retirement.
    """
    if not await tracked_todo_service.archive_tracked_todo(
        doc.id, doc.user_id, reason="its owner is not a GAIA user"
    ):
        raise RuntimeError(f"Could not archive todo {doc.id}, whose owner is not a GAIA user")
    await todo_repository.update(doc.id, user_id=doc.user_id, update=TodoUpdate(scheduled_at=None))
    return f"no_owner:{doc.id}"


async def execute_tracked_todo(
    ctx: Mapping[str, object],  # noqa: ARG001 -- ARQ injects ctx positionally into every registered task
    todo_id: str,
    origin: TriggerOrigin | None = None,
    scheduled_for: int | None = None,
    coalesced: list[TriggerOrigin] | None = None,
    trigger_window: int | None = None,
) -> str:
    """Execute a tracked todo on its schedule, on a trigger, or for the events its window held.

    Holds a Redis lock for the run. A trigger run also takes every event held for
    the todo, and every run ends by scheduling a drain for events that landed
    meanwhile. All but todo_id are parameters because ARQ's ctx is the worker's.
    """
    log.set(
        todo_id=todo_id,
        trigger_origin=origin.trigger_name if origin else None,
        scheduled_for=scheduled_for,
    )
    log.info("tracked_todo.execute_started", todo_id=todo_id)

    if trigger_window is not None and (deferred := await _defer_drain(todo_id, trigger_window)):
        return deferred

    pool = await RedisPoolManager.get_pool()
    acquired = await pool.set(
        RUN_LOCK_KEY.format(todo_id=todo_id), "1", nx=True, ex=LOCK_TTL_SECONDS
    )
    if not acquired:
        return await _handle_held_lock(todo_id, origin, coalesced or [])

    try:
        with analytics_context(worker_context(_fired_by(origin, coalesced, trigger_window))):
            if origin is None and trigger_window is None:
                return await _execute_todo_with_retry(
                    todo_id, None, parse_occurrence_stamp(scheduled_for, todo_id)
                )
            events = await _take_trigger_events(todo_id, origin, coalesced or [])
            if not events:
                return f"skipped:{todo_id} (no held trigger events)"
            if answer := next(
                (e for e in events if e.trigger_name == QUESTION_ANSWERED_TRIGGER), None
            ):
                # The answer continues the run that asked, wherever the drain put it; the rest run after.
                if others := [e for e in events if e is not answer]:
                    await _hold_fire_events_for_catch_up(todo_id, others[0], others[1:])
                return await _execute_todo_with_retry(todo_id, answer)
            # A trigger run is not an occurrence of the schedule, so it is never stale.
            first, *rest = events
            return await _execute_todo_with_retry(todo_id, first, coalesced=rest)
    finally:
        await _release_run_lock(pool, todo_id)


def _fired_by(
    origin: TriggerOrigin | None,
    coalesced: Sequence[TriggerOrigin] | None,
    trigger_window: int | None,
) -> Trigger:
    """Attribute a run to the trigger that woke it (a window drain included), else to its schedule or a deadline."""
    wakes = [origin, *(coalesced or [])] if origin is not None else []
    if trigger_window is None and all(
        w.trigger_name == SUBSCRIPTION_EXPIRED_TRIGGER for w in wakes
    ):
        return Trigger.SCHEDULE
    return Trigger.INTEGRATION_TRIGGER


async def _defer_drain(todo_id: str, trigger_window: int) -> str | None:
    """Return why the drain of the window ending at trigger_window does not run now, or None.

    A desk's due briefing answers what it holds. Otherwise it waits for a later
    window a run has opened, which quiet hours stretch to their end when the
    todo's gate holds every event it carries.
    """
    log.set(trigger_window=trigger_window)
    if (doc := await todo_repository.get_by_id(todo_id)) is not None:
        due = doc.scheduled_at is not None and doc.scheduled_at <= datetime.now(UTC)
        if due and _answers_held_events(doc):
            return f"deferred:{todo_id} (its scheduled run answers the held events)"
        if (hold := await _quiet_hours_hold(doc)) is not None:
            await stretch_trigger_window(todo_id, hold.until)
    later_window = await trigger_window_end(todo_id)
    if later_window is not None and later_window > trigger_window:
        await reschedule_todo_trigger_drain(todo_id)
        return f"deferred:{todo_id} (trigger window open until {later_window})"
    return None


def _answers_held_events(doc: TodoDocument) -> bool:
    """Whether the todo's scheduled run answers its held events, as a desk reads what changed."""
    return doc.external_ref is not None and doc.external_ref.source is ExternalRefSource.INBOX_DESK


async def _quiet_hours_hold(doc: TodoDocument) -> GateHold | None:
    """Return the hold every event held for the todo waits on, or None when any may run now.

    An urgent event, or one from a watch with no gate, may; a run that carries it carries all.
    """
    events = await held_todo_trigger_events(doc.id)
    if not events or any(event.quiet_hours_bypass for event in events):
        return None
    gates = {subscription.id: subscription.gate for subscription in doc.trigger_subscriptions}
    holds = [
        await quiet_hours_hold(gates.get(subscription_id), doc.user_id)
        for subscription_id in {event.subscription_id for event in events}
    ]
    return None if None in holds else holds[0]


async def _release_run_lock(pool: ArqRedis, todo_id: str) -> None:
    """Release a todo's run lock, whoever held it, then drain the events held meanwhile."""
    await pool.delete(RUN_LOCK_KEY.format(todo_id=todo_id))
    # After the release, so a drain scheduled for now cannot find this run's lock.
    await reschedule_todo_trigger_drain(todo_id)


async def _take_trigger_events(
    todo_id: str, origin: TriggerOrigin | None, coalesced: list[TriggerOrigin]
) -> list[TriggerOrigin]:
    """Return the events this fire carries, then every event held for the todo."""
    carried = [origin, *coalesced] if origin is not None else coalesced
    held = await drain_todo_trigger_events(todo_id)
    # None is a Redis outage, already logged; the held events stay for the next drain.
    return carried if held is None else [*carried, *held]


async def _handle_held_lock(
    todo_id: str, origin: TriggerOrigin | None, coalesced: list[TriggerOrigin]
) -> str:
    """Skip a scheduled run when the lock is held; hold a trigger fire's events for the next run.

    The next scan picks a scheduled run back up. A trigger fire has no next scan,
    and self-wiring lands its reply exactly while the run that sent the email is
    finishing, so the events wait in the todo's buffer for the drain run.
    """
    if origin is None:
        log.info("tracked_todo.execute_lock_held", todo_id=todo_id)
        return f"skipped:{todo_id} (lock held)"

    for event in [origin, *coalesced]:
        if await buffer_todo_trigger_event(todo_id, event):
            continue
        log.error(
            "tracked_todo.trigger_event_lost_lock_held",
            todo_id=todo_id,
            trigger_name=event.trigger_name,
            subscription_id=event.subscription_id,
        )
        doc = await todo_repository.get_by_id(todo_id)
        if doc is not None:
            await record_todo_activity(
                todo_id,
                doc.user_id,
                TodoActivityEvent.RUN_SKIPPED,
                {"reason": RunSkipReason.RUN_IN_PROGRESS, "trigger": event.trigger_name},
            )
    log.info("tracked_todo.trigger_fire_held", todo_id=todo_id, events=1 + len(coalesced))
    return f"held:{todo_id} (lock held)"


async def _hold_fire_events_for_catch_up(
    todo_id: str, origin: TriggerOrigin, coalesced: Sequence[TriggerOrigin]
) -> None:
    """Hold drained fire events again for the catch-up drain instead of dropping them."""
    # Buffering schedules the drain itself, so this is also the catch-up arrangement.
    for event in [origin, *coalesced]:
        if not await buffer_todo_trigger_event(todo_id, event):
            log.error(
                "tracked_todo.trigger_event_lost_paused",
                todo_id=todo_id,
                trigger_name=event.trigger_name,
                subscription_id=event.subscription_id,
            )


async def _paused_result(
    doc: TodoDocument,
    user_tz: Timezone,
    origin: TriggerOrigin | None,
    coalesced: Sequence[TriggerOrigin],
) -> str | None:
    """Skip a run the account cannot make, holding fire events for the catch-up drain."""
    if not await _app_missing(doc):
        return None
    # Like a lapsed workflow: skip this occurrence, keep the schedule, run again once it clears.
    if origin is None:
        await _advance_schedule(
            doc, user_tz.value, one_time_rerun_at=datetime.now(UTC) + PAUSED_RUN_RECHECK
        )
    else:
        await _hold_fire_events_for_catch_up(doc.id, origin, coalesced)
    await record_todo_activity(
        doc.id,
        doc.user_id,
        TodoActivityEvent.RUN_SKIPPED,
        {"reason": RunSkipReason.APP_NOT_CONNECTED, "app": GMAIL_INTEGRATION_ID},
    )
    log.set(tracked_todo={"paused": RunSkipReason.APP_NOT_CONNECTED.value})
    return f"paused:{doc.id}"


async def _asking_result(
    doc: TodoDocument,
    user_tz: Timezone,
    origin: TriggerOrigin | None,
    coalesced: Sequence[TriggerOrigin],
) -> str | None:
    """Hold a fire while the todo's last run waits on the user's answer; the answer closes it first, so its run goes.

    A recurring todo moves to its next occurrence, a one-time todo to the question's expiry,
    and the events a watch caught meanwhile wait for the catch-up drain.
    """
    question = await open_question_of(doc.user_id, WaiterKind.TODO, doc.id)
    if question is None:
        return None
    if origin is None:
        await _advance_schedule(doc, user_tz.value, one_time_rerun_at=_expiry_of(question, doc.id))
    else:
        await _hold_fire_events_for_catch_up(doc.id, origin, coalesced)
    await record_todo_activity(
        doc.id,
        doc.user_id,
        TodoActivityEvent.RUN_SKIPPED,
        {"reason": RunSkipReason.WAITING_ON_ANSWER, "subject": question.subject_name},
    )
    log.set(tracked_todo={"asking": True})
    return f"asking:{doc.id}"


async def _question_expiry(doc: TodoDocument) -> datetime | None:
    """Return when the question the todo's run just asked expires, spread per todo; None when none is open."""
    question = await open_question_of(doc.user_id, WaiterKind.TODO, doc.id)
    return None if question is None else _expiry_of(question, doc.id)


def _expiry_of(question: WaitDocument, todo_id: str) -> datetime:
    return question.created_at + QUESTION_TTL + spread_offset(todo_id)


async def _execute_todo_with_retry(
    todo_id: str,
    origin: TriggerOrigin | None = None,
    armed_for: datetime | None = None,
    coalesced: Sequence[TriggerOrigin] = (),
) -> str:
    """Fetch the todo, execute it, and handle retry/recurrence logic on the result."""
    doc = await todo_repository.get_by_id(todo_id)
    if not doc:
        log.warning("tracked_todo.execute_not_found", todo_id=todo_id)
        return f"not_found:{todo_id}"

    if skipped := await _skip_reason(doc, origin, armed_for):
        return skipped
    user_id = doc.user_id
    retry_count = doc.gaia_retry_count

    owner = await _owner_ready_to_run(doc, origin, coalesced)
    if isinstance(owner, str):
        return owner
    user_data, user_tz = owner

    outcome = "success"
    finished: FinishedTodoRun | None = None
    try:
        finished = await _execute_on_executor(
            doc, user_data=user_data, user_tz=user_tz, origin=origin, coalesced=coalesced
        )
    except ExecutorBusyError:
        # Another run holds the todo's chat: wait as for a held run lock, never a spent attempt.
        return await _handle_held_lock(todo_id, origin, list(coalesced))
    except TodoRunCancelledError:
        # The user chose to stop it: never retried, and the schedule moves on as after a finish.
        outcome = "cancelled"
    except Exception as exc:
        log.exception("tracked_todo.execution_failed", todo_id=todo_id, error=str(exc))
        new_retry_count = retry_count + 1
        if new_retry_count < MAX_RETRY_ATTEMPTS:
            return await _schedule_retry(doc, new_retry_count, origin, coalesced)
        if doc.recurrence:
            await _give_up_occurrence(doc, user_tz.value, origin)
            return f"gave_up:{todo_id} (max retries reached; the next occurrence is armed)"
        await todo_repository.update(
            todo_id, user_id=user_id, update=TodoUpdate(gaia_retry_count=new_retry_count)
        )
        await _mark_todo_failed(todo_id, user_id, doc)
        return f"failed:{todo_id} (max retries reached)"

    return await _after_the_run(doc, user_tz.value, origin, finished, outcome)


async def _after_the_run(
    doc: TodoDocument,
    user_tz: str,
    origin: TriggerOrigin | None,
    finished: FinishedTodoRun | None,
    outcome: str,
) -> str:
    """Move a delivered run's todo on to its next occurrence; a one-time todo that asked, to its question's expiry.

    The run is delivered, so a failure queueing what follows must not run it again. A watch
    firing is not the todo's schedule, so only a scheduled run moves it on.
    """
    rerun_at = None
    if finished is not None and finished.asked and not doc.recurrence:
        rerun_at = await _question_expiry(doc)
    advanced = origin is None and await _advance_schedule(doc, user_tz, one_time_rerun_at=rerun_at)
    if not advanced:
        await todo_repository.update(
            doc.id, user_id=doc.user_id, update=TodoUpdate(gaia_retry_count=0)
        )
    return f"{outcome}:{doc.id}"


async def _begin_run(
    doc: TodoDocument,
    origin: TriggerOrigin | None,
    coalesced: Sequence[TriggerOrigin],
    user_tz: Timezone,
) -> str | None:
    """Settle what a run answers for before any LLM work; return the result of a walled run.

    A trigger run opens its window, then meets the cost wall, so a walled run still
    counts as its window's one run. A walled scheduled run waits for the wall to lift
    and keeps its held wake-ups; one that runs answers every wake-up held for it.
    A hidden todo spends nothing of the user's, so no wall stops it and none is told of.
    """
    if doc.hidden:
        return None
    if origin is not None:
        log.set(trigger_events=1 + len(coalesced))
        await open_trigger_window(trigger_window(doc))
    feature_key = TRIGGER_TODO_FEATURE_KEY if origin is not None else PRIMARY_METERED_FEATURE
    try:
        await enforce_cost_budget(doc.user_id, feature_key=feature_key)
    except CostBudgetExceededException as walled:
        if origin is None:
            await _wait_out_the_wall(doc, user_tz, walled)
        return await _walled_result(doc.id, doc.user_id, walled)
    if origin is None and _answers_held_events(doc):
        answered = await drain_todo_trigger_events(doc.id)
        log.set(trigger_events_answered=len(answered or []))
    return None


async def _wait_out_the_wall(
    doc: TodoDocument, user_tz: Timezone, walled: CostBudgetExceededException
) -> None:
    """Move a walled scheduled run to when the wall lifts, spread per todo; a recurring one to its next run.

    The user hears it once per window, not once per todo: the notice is keyed on the reset.
    """
    if walled.reset_time is None:
        raise ValueError(f"the cost wall refused todo {doc.id} without naming when it lifts")
    await notify_tracked_todos_paused(doc.user_id, walled.reset_time, user_tz)
    await _advance_schedule(
        doc, user_tz.value, one_time_rerun_at=walled.reset_time + spread_offset(doc.id)
    )


async def _walled_result(todo_id: str, user_id: str, walled: CostBudgetExceededException) -> str:
    """Skip a run the cost wall refused, naming when it lifts: expected while spent, never a failed job."""
    await record_todo_activity(
        todo_id,
        user_id,
        TodoActivityEvent.RUN_SKIPPED,
        {"reason": RunSkipReason.USAGE_LIMIT, "period": walled.period.value},
    )
    log.set(tracked_todo={"walled": walled.period.value})
    return f"walled:{todo_id}"


async def _schedule_retry(
    doc: TodoDocument,
    attempt: int,
    origin: TriggerOrigin | None,
    coalesced: Sequence[TriggerOrigin],
) -> str:
    """Queue the next attempt of a failed run on the backoff ladder."""
    if not 1 <= attempt <= len(RETRY_BACKOFF):
        raise ValueError(
            f"retry attempt {attempt} has no rung on the {len(RETRY_BACKOFF)}-rung ladder"
        )
    backoff = RETRY_BACKOFF[attempt - 1]
    next_attempt = datetime.now(UTC) + backoff
    if origin is None:
        # Parked on the backoff target: left in the past, scheduled_at matches
        # the safety net's due-query, which fires it on the next 30-minute scan.
        parked = await todo_repository.update_if_scheduled_at(
            doc.id,
            doc.user_id,
            expected=doc.scheduled_at,
            update=TodoUpdate(gaia_retry_count=attempt, scheduled_at=next_attempt),
        )
        if parked is None:
            # Completed or rescheduled while it ran: that ending or that time stands.
            log.info("tracked_todo.retry_dropped_moved_during_run", todo_id=doc.id)
            return f"retry_dropped:{doc.id}"
        await schedule_execution(doc.id, next_attempt)
    else:
        await todo_repository.update(
            doc.id, user_id=doc.user_id, update=TodoUpdate(gaia_retry_count=attempt)
        )
        # Carries origin and every event it coalesced, or the retry loses the payloads
        # it was woken for; no occurrence job id, which would fold it into a scheduled run.
        await enqueue_worker_job(
            await RedisPoolManager.get_pool(),
            EXECUTE_TRACKED_TODO_TASK,
            doc.id,
            origin,
            coalesced=list(coalesced),
            _defer_until=next_attempt,
        )
    await record_todo_activity(
        doc.id,
        doc.user_id,
        TodoActivityEvent.RETRY_SCHEDULED,
        {"attempt": attempt + 1, "of": MAX_RETRY_ATTEMPTS, "at": next_attempt.isoformat()},
    )
    log.info(
        "tracked_todo.retry_enqueued",
        todo_id=doc.id,
        next_attempt=next_attempt.isoformat(),
        attempt=attempt,
        max_attempts=MAX_RETRY_ATTEMPTS,
    )
    return f"retry:{doc.id} (attempt {attempt})"


async def _owner_ready_to_run(
    doc: TodoDocument, origin: TriggerOrigin | None, coalesced: Sequence[TriggerOrigin]
) -> tuple[AuthenticatedUser, Timezone] | str:
    """Return the owner and their timezone for a fire that runs, or the result of one that does not.

    One user fetch per run, reused for the next-run computation so a timezone change
    applies at once. The owner check comes first: a todo with no owner is retired,
    not paused for a plan nobody holds.
    """
    try:
        user_data, user_tz = await _load_user_with_tz(doc.user_id)
    except OwnerNotFoundError as missing:
        log.error(
            "tracked_todo.owner_not_a_user", todo_id=doc.id, user_id=doc.user_id, error=str(missing)
        )
        return await _retire_ownerless_todo(doc)
    if withheld := await _withheld_result(doc, user_tz, origin, coalesced):
        return withheld
    if paused := await _paused_result(doc, user_tz, origin, coalesced):
        return paused
    if asking := await _asking_result(doc, user_tz, origin, coalesced):
        return asking
    if walled := await _begin_run(doc, origin, coalesced, user_tz):
        return walled
    return user_data, user_tz


async def _withheld_result(
    doc: TodoDocument,
    user_tz: Timezone,
    origin: TriggerOrigin | None,
    coalesced: Sequence[TriggerOrigin],
) -> str | None:
    """Return the result of a fire the todo's pause, or its owner's deletion, lapsed plan or absence withholds, or None."""
    if doc.pause_reason is not None:
        log.info("tracked_todo.execute_paused", todo_id=doc.id, pause_reason=doc.pause_reason)
        await _hold_events_while_paused(doc.id, origin, coalesced)
        return f"paused:{doc.id}"
    if await is_being_deleted(doc.user_id):
        # Not paused: a restore touches no schedule, so the next occurrence just runs again.
        if origin is None:
            await _advance_schedule(
                doc, user_tz.value, one_time_rerun_at=datetime.now(UTC) + PAUSED_RUN_RECHECK
            )
        return f"skipped:{doc.id} (account being deleted)"
    if not await is_paid(doc.user_id):
        log.warning(
            "tracked_todo.paused_subscription_required", todo_id=doc.id, user_id=doc.user_id
        )
        capture_paywall_block(doc.user_id, PAYWALL_FEATURE_TRACKED_TODO)
        await _pause_for_owner(
            doc,
            DeactivationReason.SUBSCRIPTION_LAPSED,
            RunSkipReason.SUBSCRIPTION_LAPSED,
            origin,
            coalesced,
        )
        return f"paused:{doc.id} (subscription required)"
    if await activity_status_of(doc.user_id) is ActivityStatus.DORMANT:
        log.info("tracked_todo.paused_owner_dormant", todo_id=doc.id, user_id=doc.user_id)
        await _pause_for_owner(
            doc,
            DeactivationReason.USER_DORMANT,
            RunSkipReason.USER_DORMANT,
            origin,
            coalesced,
        )
        return f"paused:{doc.id} (owner dormant)"
    return None


async def _hold_events_while_paused(
    todo_id: str, origin: TriggerOrigin | None, coalesced: Sequence[TriggerOrigin]
) -> None:
    """Keep a paused todo's trigger events for the resume to replay; a scheduled fire carries none."""
    events = [origin, *coalesced] if origin is not None else list(coalesced)
    for event in events:
        if not await hold_trigger_event_while_paused(todo_id, event):
            log.error(
                "tracked_todo.trigger_event_lost_paused",
                todo_id=todo_id,
                trigger_name=event.trigger_name,
                subscription_id=event.subscription_id,
            )


async def _pause_for_owner(
    doc: TodoDocument,
    reason: DeactivationReason,
    skipped: RunSkipReason,
    origin: TriggerOrigin | None,
    coalesced: Sequence[TriggerOrigin],
) -> None:
    """Pause a todo for its owner's state, so it is withheld once rather than every fire.

    resume_paused_for(reason) undoes it and replays the trigger events held meanwhile.
    """
    await todo_repository.update(
        doc.id, user_id=doc.user_id, update=TodoUpdate(pause_reason=reason)
    )
    await record_todo_activity(
        doc.id, doc.user_id, TodoActivityEvent.RUN_SKIPPED, {"reason": skipped}
    )
    await _hold_events_while_paused(doc.id, origin, coalesced)


async def _give_up_occurrence(
    doc: TodoDocument, user_tz: str, origin: TriggerOrigin | None
) -> None:
    """Record and report a recurring todo's failed occurrence, then arm its next one.

    Labelling it failed would stop every later run until a human noticed, for an
    outage that is usually gone by the next occurrence.
    """
    await record_todo_activity(
        doc.id,
        doc.user_id,
        TodoActivityEvent.OCCURRENCE_GIVEN_UP,
        {"attempts": MAX_RETRY_ATTEMPTS},
    )
    await _notify_run_failed(doc, RunAfter.NEXT_OCCURRENCE)
    # A watch's run is not the schedule's occurrence: only the retry count is its to clear.
    advanced = origin is None and await _advance_schedule(doc, user_tz)
    if not advanced:
        await todo_repository.update(
            doc.id, user_id=doc.user_id, update=TodoUpdate(gaia_retry_count=0)
        )
    log.info("tracked_todo.occurrence_given_up", todo_id=doc.id)


async def _advance_schedule(
    doc: TodoDocument, user_tz: str, *, one_time_rerun_at: datetime | None = None
) -> bool:
    """Move scheduled_at to the next run and queue it; False when it was rescheduled mid-run.

    A one-time todo either reruns at one_time_rerun_at, or its run settles it: closed,
    rescheduled by the run, or given a next step by code (_settle_one_shot_run).
    """
    if not doc.recurrence and one_time_rerun_at is None:
        return await _settle_one_shot_run(doc)
    next_run = (
        next_occurrence(doc.recurrence, user_tz, anchor=doc.scheduled_at)
        if doc.recurrence
        else one_time_rerun_at
    )
    advanced = await todo_repository.update_if_scheduled_at(
        doc.id,
        doc.user_id,
        expected=doc.scheduled_at,
        update=TodoUpdate(gaia_retry_count=0, scheduled_at=next_run),
    )
    if advanced is None:
        # The run or the user set a new time while it ran; that time and its queued fire stand.
        log.info("tracked_todo.rescheduled_during_run", todo_id=doc.id)
        return False
    if next_run:
        await schedule_execution(doc.id, next_run)
        await record_todo_activity(
            doc.id,
            doc.user_id,
            TodoActivityEvent.SCHEDULED,
            {"run_at": next_run.isoformat()}
            | ({"recurrence": doc.recurrence} if doc.recurrence else {}),
        )
        log.info("tracked_todo.re_enqueued", todo_id=doc.id, next_run=next_run.isoformat())
    return True


async def _record_open_state_repair(woke: TodoDocument, next_check: datetime) -> None:
    """Say loudly, in the todo's activity, the log and analytics, that code had to park it."""
    await record_todo_activity(
        woke.id,
        woke.user_id,
        TodoActivityEvent.OPEN_STATE_REPAIRED,
        {"check_at": next_check.isoformat()},
    )
    waiting_on = woke.waiting_on.value if woke.waiting_on else None
    log.warning("tracked_todo.open_state_repaired", todo_id=woke.id, waiting_on=waiting_on)
    capture(UserId(woke.user_id), TodosOpenStateRepaired(todo_id=woke.id, waiting_on=waiting_on))


async def _settle_one_shot_run(woke: TodoDocument) -> bool:
    """Leave a one-time todo closed or with a next step; False when its run already did.

    The run is delivered, so a failure here must not run it again: parking is the
    one write that has to land, and it is recorded loudly because it means the model failed.
    """
    current = await todo_repository.get_by_id(woke.id)
    settlement = settle(woke, current)
    if settlement is Settlement.NOTHING:
        log.info("tracked_todo.settled_by_its_run", todo_id=woke.id)
        return False
    park = settlement is Settlement.PARK_AS_UNPLANNED
    next_check = parked_check_at(woke.id, datetime.now(UTC)) if park else None
    update = (
        TodoUpdate(
            gaia_retry_count=0,
            scheduled_at=next_check,
            waiting_on=WaitingOn.UNPLANNED,
        )
        if park
        else TodoUpdate(gaia_retry_count=0, scheduled_at=None)
    )
    parked = await todo_repository.update_if_scheduled_at(
        woke.id, woke.user_id, expected=woke.scheduled_at, update=update
    )
    if parked is None:
        log.info("tracked_todo.rescheduled_during_run", todo_id=woke.id)
        return False
    if next_check is not None:
        await schedule_execution(woke.id, next_check)
        await _record_open_state_repair(woke, next_check)
    return True


# Todos whose every run reads Gmail: the desk triages it, a thread todo fetches its thread.
_GMAIL_REF_SOURCES = frozenset({ExternalRefSource.INBOX_DESK, ExternalRefSource.GMAIL_THREAD})


def _reads_gmail(doc: TodoDocument) -> bool:
    return doc.external_ref is not None and doc.external_ref.source in _GMAIL_REF_SOURCES


async def _app_missing(doc: TodoDocument) -> bool:
    """Whether the todo cannot run right now: Gmail work without Gmail connected."""
    return _reads_gmail(doc) and GMAIL_INTEGRATION_ID not in await get_connected_integration_ids(
        doc.user_id
    )


async def _skip_reason(
    doc: TodoDocument, origin: TriggerOrigin | None, armed_for: datetime | None
) -> str | None:
    """Return the result of a fire this todo must not run, or None when it runs."""
    todo_id = doc.id
    if doc.completed:
        log.info("tracked_todo.execute_already_completed", todo_id=todo_id)
        return f"completed:{todo_id}"

    # Skip expired todos — let maintenance sweep handle gracefully. Clearing the
    # schedule stops the safety net re-queueing this skip every 30 minutes.
    if has_expired(doc, datetime.now(UTC)):
        log.info(
            "tracked_todo.execute_expired",
            todo_id=todo_id,
            expires_at=doc.expires_at.isoformat() if doc.expires_at else None,
        )
        if doc.scheduled_at is not None:
            await todo_repository.update(
                todo_id, user_id=doc.user_id, update=TodoUpdate(scheduled_at=None)
            )
            await record_todo_activity(
                todo_id,
                doc.user_id,
                TodoActivityEvent.RUN_SKIPPED,
                {"reason": RunSkipReason.EXPIRED}
                | ({"expires_at": doc.expires_at.isoformat()} if doc.expires_at else {}),
            )
        return f"expired:{todo_id}"

    # Skip failed todos — user must manually reset before re-execution
    if FAILED_LABEL in doc.labels:
        log.info("tracked_todo.execute_marked_failed", todo_id=todo_id)
        return f"skipped:{todo_id} (marked failed)"

    if origin is None and not _fires_current_schedule(doc, armed_for):
        scheduled = doc.scheduled_at.isoformat() if doc.scheduled_at else None
        log.warning(
            "tracked_todo.stale_fire_skipped",
            todo_id=todo_id,
            scheduled_at=scheduled,
            armed_for=armed_for.isoformat() if armed_for else None,
        )
        await record_todo_activity(
            todo_id,
            doc.user_id,
            TodoActivityEvent.RUN_SKIPPED,
            {"reason": RunSkipReason.STALE_OCCURRENCE}
            | ({"scheduled_at": scheduled} if scheduled else {}),
        )
        return f"stale_occurrence:{todo_id}"
    return None


def _fires_current_schedule(doc: TodoDocument, armed_for: datetime | None) -> bool:
    """Whether a scheduled fire is for the occurrence the todo's scheduled_at names.

    ARQ cannot cancel a deferred job, so a reschedule leaves the old one queued. A
    stamped fire must match to the second; an unstamped one, queued before jobs
    carried their occurrence, cannot say which it was for and runs only when due.
    """
    if doc.scheduled_at is None:
        return False
    if armed_for is None:
        return doc.scheduled_at <= datetime.now(UTC) + TODO_SCHEDULE_FIRE_GRACE
    return occurrence_stamp(doc.scheduled_at) == occurrence_stamp(armed_for)


def _event_names(wakes: Sequence[TriggerOrigin]) -> list[str]:
    return sorted({wake.trigger_name for wake in wakes})


def _woken_by(origin: TriggerOrigin | None, coalesced: Sequence[TriggerOrigin]) -> ActivityFacts:
    """Name what woke a run, as facts for its activity.md entries."""
    if origin is None:
        return {"woken_by": TodoWakeKind.SCHEDULE}
    names = ",".join(_event_names([origin, *coalesced]))
    return {"woken_by": TodoWakeKind.TRIGGER, "events": 1 + len(coalesced), "triggers": names}


def _message_class(
    origin: TriggerOrigin | None, coalesced: Sequence[TriggerOrigin]
) -> ProactiveMessageClass:
    """URGENT when an event the trigger gate let through quiet hours woke the run."""
    events = [origin, *coalesced] if origin else []
    return message_class(any(event.quiet_hours_bypass for event in events))


def _wake(origin: TriggerOrigin | None, coalesced: Sequence[TriggerOrigin]) -> TodoRunWake:
    """Say what woke a run, for the user's side of the todo's chat."""
    if origin is None:
        return TodoRunWake(
            kind=TodoWakeKind.SCHEDULE,
            trigger_names=[],
            approval_summary=None,
        )
    wakes = [origin, *coalesced]
    events = [wake for wake in wakes if not wake.written_by_gaia]
    if events:
        return TodoRunWake(
            kind=TodoWakeKind.TRIGGER, trigger_names=_event_names(events), approval_summary=None
        )
    expired = sorted(
        {
            SubscriptionExpiredPayload.model_validate(wake.payload).trigger_name
            for wake in wakes
            if wake.trigger_name == SUBSCRIPTION_EXPIRED_TRIGGER
        }
    )
    if expired:
        return TodoRunWake(
            kind=TodoWakeKind.WATCH_EXPIRED, trigger_names=expired, approval_summary=None
        )
    # A met wait has no wake kind of its own yet, so the user sees its trigger name.
    return TodoRunWake(
        kind=TodoWakeKind.TRIGGER, trigger_names=_event_names(wakes), approval_summary=None
    )


def _todo_run(
    doc: TodoDocument,
    trigger_type: TriggerType,
    wake: TodoRunWake,
    message_class: ProactiveMessageClass,
) -> TodoRun:
    """Name one run of the todo, attributed to whatever bound this job's analytics context."""
    return TodoRun(
        todo_id=doc.id,
        run_id=str(uuid4()),
        title=doc.title,
        trigger_type=trigger_type,
        runs_once=doc.runs_once,
        wake=wake,
        attribution=current_analytics_context().attribution,
        message_class=message_class,
    )


def _integrations_of(doc: TodoDocument) -> list[str]:
    """Return the integrations the todo is about: its mail thread's or mailbox's, then those it watches.

    Its run opens holding them: 237 of 287 such runs in prod activated Gmail themselves.
    """
    named = [
        GMAIL_INTEGRATION_ID if _reads_gmail(doc) else None,
        *(get_integration_for_trigger(watch.trigger_name) for watch in doc.trigger_subscriptions),
    ]
    return list(dict.fromkeys(name for name in named if name))


def _trigger_type(origin: TriggerOrigin | None) -> TriggerType:
    """Name what woke this run: its own schedule, or a watch that fired."""
    return TriggerType.SCHEDULED_TODO if origin is None else TriggerType.TODO_TRIGGER


@unit_of_work
async def _open_todo_chat(doc: TodoDocument) -> tuple[str, TodoDocument]:
    """Return the todo's own chat, created on first use, and the todo as its run reads it."""
    conversation_id = await get_or_create_todo_conversation(doc.user_id, doc.id, doc.title)
    return conversation_id, await with_desk_notes(doc)


async def _execute_on_executor(
    doc: TodoDocument,
    *,
    user_data: AuthenticatedUser,
    user_tz: Timezone,
    origin: TriggerOrigin | None = None,
    coalesced: Sequence[TriggerOrigin] = (),
) -> FinishedTodoRun | None:
    """Run the todo on the executor and return what it finished as; None when it parked on an approval.

    Its delivery step writes the finish entry and any message. A question's answer (the
    user's reply in a chat app, the event it waited on) continues the run that asked, in its
    chat and on its thread, with the answer as its input.
    """
    todo_id = doc.id
    user_id = doc.user_id
    woken_by = _woken_by(origin, coalesced)
    answered = _answer_of(origin)
    if answered is not None:
        conversation_id = answered.conversation_id
        task = question_answered_brief(answered.question, answered.answer)
    else:
        # The todo's own chat, reused by every run so the user can follow them in one
        # place; run_todo_on_executor starts each new run on an empty executor thread.
        conversation_id, noted = await _open_todo_chat(doc)
        task = await _run_brief(noted, user_tz, origin, coalesced)

    try:
        finished = await run_todo_on_executor(
            TodoRunRequest(
                user=user_data,
                todo_run=_todo_run(
                    doc,
                    _trigger_type(origin),
                    _wake(origin, coalesced),
                    _message_class(origin, coalesced),
                ),
                task=task,
                conversation_id=conversation_id,
                fresh_thread=answered is None,
                their_words=await words_for_todo(doc),
                answered=TypedAnswer(question=answered.question, words=answered.typed)
                if answered is not None and answered.typed
                else None,
                apps_read_only=doc.reads_only_from_apps,
                integration_ids=_integrations_of(doc),
                on_started=partial(
                    record_todo_activity,
                    todo_id,
                    user_id,
                    TodoActivityEvent.RUN_STARTED,
                    {**woken_by, "conversation": conversation_id},
                ),
            )
        )
    except ExecutorBusyError:
        # A follow-up turn or an approval's run holds the chat: this run waits, it did not fail.
        await record_todo_activity(
            todo_id,
            user_id,
            TodoActivityEvent.RUN_SKIPPED,
            {"reason": RunSkipReason.CHAT_BUSY, **woken_by},
        )
        raise
    except TodoRunCancelledError:
        await record_todo_activity(todo_id, user_id, TodoActivityEvent.RUN_CANCELLED, woken_by)
        raise
    except Exception as exc:
        await record_todo_activity(
            todo_id,
            user_id,
            TodoActivityEvent.RUN_FAILED,
            {**woken_by, "error": type(exc).__name__},
        )
        raise
    log.info("tracked_todo.run_completed", todo_id=todo_id)
    return finished


def _answer_of(origin: TriggerOrigin | None) -> QuestionAnsweredPayload | None:
    """Return the question and its answer when this run continues the run that asked it."""
    if origin is None or origin.trigger_name != QUESTION_ANSWERED_TRIGGER:
        return None
    return QuestionAnsweredPayload.model_validate(origin.payload)


async def _run_brief(
    doc: TodoDocument,
    user_tz: Timezone,
    origin: TriggerOrigin | None,
    coalesced: Sequence[TriggerOrigin],
) -> str:
    """Build a new run's brief from the todo (its desk notes already in place) and its context."""
    prompt = build_execution_prompt(
        doc,
        context=await collect_run_context(doc, user_tz),
        origin=origin,
        coalesced=coalesced,
        local_now=datetime.now(user_tz.tzinfo),
        quiet_hours=await get_quiet_hours(doc.user_id),
    )
    return prompt


class _ResumeJob(NamedTuple):
    """A resume_tracked_todo job's arguments, in its enqueue order."""

    todo_id: str
    conversation_id: str
    approval_id: str
    receipt: str


async def resume_tracked_todo(
    ctx: Mapping[str, object],  # noqa: ARG001 -- ARQ injects ctx positionally into every registered task
    todo_id: str,
    conversation_id: str,
    approval_id: str,
    receipt: str,
    attempt: int = 0,
) -> str:
    """Continue a parked execution in its OWN conversation after an approval.

    A resume must inherit the parked run's thread — its reasoning, partial tool
    results, and checkpoint live there — so unlike a new run it does not reset the
    todo chat's executor thread. If a newer run has reset it since, the resume
    reads that run's thread instead; the ticket it redeems names what was approved.
    """
    log.set(todo_id=todo_id, approval_id=approval_id)
    job = _ResumeJob(todo_id, conversation_id, approval_id, receipt)
    pool = await RedisPoolManager.get_pool()
    acquired = await pool.set(
        RUN_LOCK_KEY.format(todo_id=todo_id), "1", nx=True, ex=LOCK_TTL_SECONDS
    )
    if not acquired:
        return await _defer_resume(pool, job, attempt, reason="lock held")

    has_ended = True
    try:
        return await _resume_holding_lock(todo_id, conversation_id, approval_id, receipt)
    except ExecutorBusyError as busy:
        # Another run holds the todo's chat (a follow-up turn, a denial's verdict
        # run): the resume waits its turn, as for the todo's lock.
        has_ended = False
        log.set_ns("tracked_todo", resume_deferred_by=type(busy).__name__)
        return await _defer_resume(pool, job, attempt, reason="executor busy")
    finally:
        try:
            await _release_run_lock(pool, todo_id)
        finally:
            if has_ended:
                await approval_ledger_repository.forget_answer(approval_id)


async def _defer_resume(pool: ArqRedis, job: _ResumeJob, attempt: int, *, reason: str) -> str:
    """Re-enqueue the resume one backoff step later, or drop it loudly past the last step."""
    if attempt >= len(LOCK_DEFER_BACKOFF):
        log.warning("tracked_todo.resume_dropped", todo_id=job.todo_id, reason=reason)
        await approval_ledger_repository.forget_answer(job.approval_id)
        # The grant entry said the run continues; the todo's log must say it did not.
        if doc := await todo_repository.get_by_id(job.todo_id):
            await record_todo_activity(
                doc.id,
                doc.user_id,
                TodoActivityEvent.RUN_SKIPPED,
                {"reason": RunSkipReason.RESUME_DROPPED, "approval": job.approval_id},
            )
        return f"resume_dropped:{job.todo_id} ({reason})"
    try:
        await enqueue_worker_job(
            pool,
            "resume_tracked_todo",
            *job,
            attempt + 1,
            _defer_until=datetime.now(UTC) + LOCK_DEFER_BACKOFF[attempt],
        )
    except Exception:
        # No later job is left to read the answer, or to forget it.
        await approval_ledger_repository.forget_answer(job.approval_id)
        raise
    return f"resume_deferred:{job.todo_id} ({reason})"


async def _resume_holding_lock(
    todo_id: str, conversation_id: str, approval_id: str, receipt: str
) -> str:
    """Continue the parked run under the lock its caller holds; a failure is recorded and raised."""
    doc = await todo_repository.get_by_id(todo_id)
    if not doc:
        return f"not_found:{todo_id}"
    if doc.completed:
        return f"completed:{todo_id}"
    if await is_being_deleted(doc.user_id):
        return f"skipped:{todo_id} (account being deleted)"
    try:
        user_data, _ = await _load_user_with_tz(doc.user_id)
    except OwnerNotFoundError as missing:
        log.error(
            "tracked_todo.owner_not_a_user", todo_id=doc.id, user_id=doc.user_id, error=str(missing)
        )
        return await _retire_ownerless_todo(doc)
    user_id = doc.user_id

    try:
        await enforce_cost_budget(user_id, feature_key=TRIGGER_TODO_FEATURE_KEY)

        row = await approval_ledger_repository.get_by_approval_id(approval_id)
        if row is None:
            raise ApprovalRequestNotFoundError()
        decision = await logged_decision(row.conversation_id, row.user_id, approval_id)
        if decision is None:
            raise ApprovalRequestNotFoundError()
        # The parked conversation, so the executor continues its own thread.
        await run_todo_on_executor(
            TodoRunRequest(
                user=user_data,
                todo_run=_todo_run(
                    doc,
                    _trigger_type(None),
                    TodoRunWake(
                        kind=TodoWakeKind.APPROVAL, trigger_names=[], approval_summary=receipt
                    ),
                    ProactiveMessageClass.ROUTINE,
                ),
                task=approval_ticket(row, decision),
                conversation_id=conversation_id,
                fresh_thread=False,
                their_words=await words_for_todo(doc),
                answered=row.answered,
                apps_read_only=doc.reads_only_from_apps,
            )
        )
        return f"resumed:{todo_id}"
    except ExecutorBusyError:
        # Never started, so nothing failed: the caller defers the resume.
        raise
    except CostBudgetExceededException as walled:
        return await _walled_result(todo_id, user_id, walled)
    except TodoRunCancelledError:
        await record_todo_activity(
            todo_id, user_id, TodoActivityEvent.RUN_CANCELLED, {"woken_by": TodoWakeKind.APPROVAL}
        )
        return f"cancelled:{todo_id}"
    except Exception as exc:
        await record_todo_activity(
            todo_id,
            user_id,
            TodoActivityEvent.RUN_FAILED,
            {"woken_by": TodoWakeKind.APPROVAL, "error": type(exc).__name__},
        )
        raise


async def continue_tracked_todo(
    ctx: Mapping[str, object],  # noqa: ARG001 -- ARQ injects ctx positionally into every registered task
    paused: PausedTodoRun,
    attempt: int = 0,
) -> str:
    """Continue a run that ran past its time slot, on its own thread and work, then deliver it.

    Waits its turn for the todo's lock and its chat as a resume does; a run that pauses
    again hands itself to the next job.
    """
    log.set(todo_id=paused.todo_id, continuation_attempt=attempt)
    pool = await RedisPoolManager.get_pool()
    lock = RUN_LOCK_KEY.format(todo_id=paused.todo_id)
    if not await pool.set(lock, "1", nx=True, ex=LOCK_TTL_SECONDS):
        return await _defer_continuation(paused, attempt, reason="lock held")
    try:
        doc = await todo_repository.get_by_id(paused.todo_id)
        if doc is None:
            return f"not_found:{paused.todo_id}"
        if await is_being_deleted(doc.user_id):
            return f"skipped:{paused.todo_id} (account being deleted)"
        user_data, _ = await _load_user_with_tz(doc.user_id)
        await run_todo_on_executor(
            TodoRunRequest(
                user=user_data,
                todo_run=paused.todo_run,
                task=paused.task,
                conversation_id=paused.conversation_id,
                fresh_thread=False,
                their_words=await words_for_todo(doc),
                answered=paused.answered,
                continues=paused,
                apps_read_only=doc.reads_only_from_apps,
            )
        )
        return f"continued:{paused.todo_id}"
    except ExecutorBusyError as busy:
        # Another run holds the todo's chat: the continuation waits its turn.
        log.set_ns("tracked_todo", continuation_deferred_by=type(busy).__name__)
        return await _defer_continuation(paused, attempt, reason="executor busy")
    finally:
        await _release_run_lock(pool, paused.todo_id)


async def _defer_continuation(paused: PausedTodoRun, attempt: int, *, reason: str) -> str:
    """Hand the continuation to a later job, or fail its run loudly past the last backoff step."""
    if attempt >= len(LOCK_DEFER_BACKOFF):
        log.error("tracked_todo.continuation_dropped", todo_id=paused.todo_id, reason=reason)
        await end_paused_work(
            paused.conversation_id, paused.user_id, paused.task_id, paused.paused_stream_id
        )
        return f"continuation_dropped:{paused.todo_id} ({reason})"
    await hand_paused_run_to_job(paused, attempt=attempt + 1, after=LOCK_DEFER_BACKOFF[attempt])
    return f"continuation_deferred:{paused.todo_id} ({reason})"


async def finish_tracked_todo_run(ctx: ArqJobContext, undone: FinishedTodoRun) -> str:
    """Finish the delivery a tracked todo run's own attempt could not: send, then record.

    The todo is never run again for it. Each try picks up only what is still
    undone, so a message already sent is not sent twice.
    """
    # The envelope already puts the job id (the run's) and job_try on the event.
    log.set(todo_id=undone.todo_id)
    left = await finish_todo_run(undone)
    if left is None:
        return f"finished:{undone.todo_id}"
    if left.finish_entry != undone.finish_entry:
        # Sent on this try, entry not written: a replay of this job would send again.
        await hand_unfinished_run_to_job(left)
        return f"sent:{undone.todo_id} (entry handed on)"
    job_try = ctx["job_try"]
    if job_try < TODO_RUN_FINISH_MAX_TRIES:
        raise Retry(defer=TODO_RUN_FINISH_RETRY_DELAY * 2 ** (job_try - 1))
    report_unfinished_run(left, f"still failing after {job_try} tries")
    return f"failed:{undone.todo_id} (gave up)"


async def _mark_todo_failed(todo_id: str, user_id: str, doc: TodoDocument) -> None:
    """Mark the todo as permanently failed and notify the user in-app."""
    await todo_repository.add_labels(todo_id, user_id=user_id, labels=[FAILED_LABEL])
    # The execution path skips failed todos until a manual reset, so leaving the
    # subscriptions armed would burn events on a todo that can never run.
    await teardown_subscriptions(todo_id, user_id, reason="failed")
    await record_todo_activity(
        todo_id,
        user_id,
        TodoActivityEvent.MARKED_FAILED,
        {"attempts": MAX_RETRY_ATTEMPTS},
    )
    log.info("tracked_todo.marked_failed", todo_id=todo_id)
    await _notify_run_failed(doc, RunAfter.STOPPED)


async def _notify_run_failed(doc: TodoDocument, after: RunAfter) -> None:
    """Tell the user that a run used up its attempts and what happens next; a failed send is only logged.

    A hidden todo's failure is logged alone: the user has never seen the todo.
    """
    if doc.hidden:
        log.error("tracked_todo.hidden_run_failed", todo_id=doc.id, title=doc.title)
        return
    try:
        await tell_user(
            Tell(
                id=notification_id(doc.user_id, "todo_run_failed", doc.id, str(doc.scheduled_at)),
                user_id=doc.user_id,
                facts=(
                    RunNotDone(
                        subject=RunSubject.TRACKED_TODO,
                        title=doc.title,
                        block=RunBlock.FAILED,
                        after=after,
                        attempts=MAX_RETRY_ATTEMPTS,
                    ),
                ),
                links=(todo_link(doc.id),),
                source=NotificationSourceEnum.BACKGROUND_JOB,
                type=NotificationType.ERROR,
                details=TodoFailedNotification(
                    kind=NotificationKind.TODO_FAILED,
                    todo_id=doc.id,
                    retry_count=MAX_RETRY_ATTEMPTS,
                ),
            )
        )
    except Exception as notify_exc:
        log.warning(
            "tracked_todo.failure_notification_failed",
            todo_id=doc.id,
            error=str(notify_exc),
        )


async def safety_net_check_orphaned_todos(_ctx: Mapping[str, object]) -> str:
    """Find scheduled tracked todos that should have run but were never picked up.

    Re-enqueues each one not already locked, with a random 0-60s jitter to
    spread load. The job is armed for the todo's scheduled_at, so a job still
    queued for that occurrence absorbs the enqueue instead of gaining a twin.
    """
    now = datetime.now(UTC)

    candidates = await todo_repository.find_due_tracked_all_users(
        now=now, max_retries=MAX_RETRY_ATTEMPTS, limit=100
    )
    log.set(tracked_todo={"candidates": len(candidates)})

    pool = await RedisPoolManager.get_pool()
    re_enqueued = 0
    skipped = 0

    for doc in candidates:
        todo_id = doc.id
        lock_exists = await pool.exists(RUN_LOCK_KEY.format(todo_id=todo_id))
        if lock_exists:
            skipped += 1
            continue

        jitter_seconds = random.randint(0, 60)  # nosec B311  # NOSONAR python:S2245 — non-crypto scheduling jitter
        run_at = now + timedelta(seconds=jitter_seconds)
        # Set by construction: the due query selects on scheduled_at <= now.
        armed_for = cast(datetime, doc.scheduled_at)
        if await schedule_execution(todo_id, armed_for, defer_until=run_at):
            re_enqueued += 1
        else:
            skipped += 1

    log.set_ns("tracked_todo", re_enqueued=re_enqueued, skipped=skipped)
    return f"re_enqueued:{re_enqueued} skipped:{skipped}"
