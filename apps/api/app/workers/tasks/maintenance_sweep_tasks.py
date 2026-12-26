"""ARQ tasks for proactive maintenance of tracked todos."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
import random
from typing import Literal, cast

from arq.connections import ArqRedis
from langchain_core.messages import BaseMessage, HumanMessage

from app.agents.llm.client import ainvoke_llm, metered_config, resolve_model
from app.agents.prompts.todo_prompts import HEALTH_CHECK_VERDICT_ONLY
from app.constants.notifications import NotificationKind
from app.constants.todos import (
    BLOCKING_LABELS,
    THREAD_EXPIRED_SUMMARY,
    TodoActivityEvent,
    TodoCompleter,
)
from app.constants.user_activity import ActivityStatus
from app.db.repositories.todos import todo_repository
from app.db.repositories.users import user_repository
from app.models.notification.details_models import DormantTodosNotification, TodoNotification
from app.models.notification.notification_models import (
    NotificationSourceEnum,
    NotificationType,
    notification_id,
)
from app.models.tell_models import Tell, TodoAttention, TodoState
from app.models.todo_models import TodoDocument, TodoUpdate
from app.services.account_deletion.lock import is_being_deleted
from app.services.canvas_markdown import bounded_canvas
from app.services.conversation.tell_queue import tell_user
from app.services.todo_activity import record_todo_activity
from app.services.todos.thread_expiry import has_expired, held_open, is_mail_thread, quiet_threads
from app.services.todos.todo_notifications import todo_link
from app.services.todos.tracked_lifecycle import complete_tracked_todo, schedule_execution
from app.services.tracked_todo_service import tracked_todo_service
from app.utils.redis_utils import RedisPoolManager
from shared.py.wide_events import log

DORMANT_DAYS = 5
WAITING_LABEL_MAX_DAYS = 8
MAX_HEALTH_CHECKS_PER_USER = 10  # Max agent health-check calls per user per sweep
# Canvas-repair page size: the cursor loop pages to a short page, so the scan is
# complete no matter how many tracked todos changed.
_MIGRATION_PAGE_SIZE = 200
_THREAD_PAGE_SIZE = 200
# The sweep runs every 2h; three runs' worth means a missed run, or a repair that lost
# a revision race, is still retried. Every older canvas was repaired long ago.
CANVAS_REPAIR_LOOKBACK = timedelta(hours=6)

# Escalating backoff between repeat notifications for the same todo: notify, then
# wait 1 day, then 3, then 7 before each repeat. After the schedule is exhausted
# the todo is muted for MUTE_DAYS so a permanently-stuck todo stops nagging.
NOTIFICATION_BACKOFF_DAYS = (1, 3, 7)
NOTIFICATION_MUTE_DAYS = 30
# Strike counter lives longer than the cooldown so the escalation level survives
# between notifications; it resets only after this much silence.
STRIKE_TTL_DAYS = 30
SECONDS_PER_DAY = 86400

# What a tier's health check decided, so the caller's counter branches are checked.
ExpiredOutcome = Literal["archived", "notified", "muted"]
DormantOutcome = Literal["requeued", "needs_attention"]


async def maintenance_sweep_tracked_todos(_ctx: Mapping[str, object]) -> str:
    """Cron task: close quiet mail threads as expired in code, then apply tiered staleness handling.

    Tiers:
    - Expired (expires_at <= now): health-check agent archives or notifies.
    - Overdue (due_date <= now, no upcoming schedule): individual notification.
    - Dormant (no update in DORMANT_DAYS): agent re-queues or bundles a digest.
    """
    now = datetime.now(UTC)
    log.info("maintenance_sweep.scan_started")

    pool = await RedisPoolManager.get_pool()

    todos = await todo_repository.list_active_tracked_all_users(limit=200)
    # A dormant owner would read none of what the sweep's LLM checks produce.
    away = await user_repository.find_activity_rows(
        ActivityStatus.DORMANT, among={todo.user_id for todo in todos}
    )
    away_ids = {user.id for user in away}
    todos = [
        todo
        for todo in todos
        if todo.user_id not in away_ids and not await is_being_deleted(todo.user_id)
    ]
    migrated = await _normalize_recent_canvases(now - CANVAS_REPAIR_LOOKBACK)
    threads_expired, closing = await _expire_quiet_threads(now)
    # A thread past its week only because a reply is pending is neither closed nor health-checked.
    todos = [t for t in todos if t.id not in closing and not held_open(t, now)]
    expired, overdue, dormant = await _classify_tracked_todos(pool, now, todos)

    # Track health-check calls per user to cap LLM usage per sweep
    health_checks_used: dict[str, int] = {}

    archived, notified_expired = await _process_expired(expired, pool, health_checks_used)
    notified_overdue = await _process_overdue(overdue, pool)
    requeued, needs_attention_todos = await _process_dormant(dormant, pool, health_checks_used)

    if needs_attention_todos:
        await _send_dormant_digest(needs_attention_todos)

    summary = (
        f"archived:{archived} notified_expired:{notified_expired} "
        f"notified_overdue:{notified_overdue} requeued:{requeued} "
        f"digest_items:{len(needs_attention_todos)}"
    )
    log.set(
        threads_expired=threads_expired,
        skipped_dormant_owners=len(away_ids),
        migrated_canvases=migrated,
        archived=archived,
        notified_expired=notified_expired,
        notified_overdue=notified_overdue,
        requeued=requeued,
        digest_items=len(needs_attention_todos),
    )
    log.info(
        "maintenance_sweep.done",
        archived=archived,
        notified_expired=notified_expired,
        notified_overdue=notified_overdue,
        requeued=requeued,
        digest_items=len(needs_attention_todos),
    )
    return summary


async def _expire_quiet_threads(now: datetime) -> tuple[int, set[str]]:
    """Page every open mail thread and close the quiet ones; return how many closed and their ids."""
    closed = 0
    closing: set[str] = set()
    after_id: str | None = None
    while True:
        page = await todo_repository.page_open_mail_threads(
            limit=_THREAD_PAGE_SIZE, after_id=after_id
        )
        quiet = await quiet_threads(page, now)
        closed += await _close_quiet_threads(quiet)
        closing |= {t.id for t in quiet}
        if len(page) < _THREAD_PAGE_SIZE:
            return closed, closing
        after_id = page[-1].id


async def _close_quiet_threads(threads: list[TodoDocument]) -> int:
    """Close each mail thread quiet a week with nothing pending as expired by housekeeping; return how many."""
    closed = 0
    for todo in threads:
        try:
            completed = await complete_tracked_todo(
                todo.id, todo.user_id, summary=THREAD_EXPIRED_SUMMARY, by=TodoCompleter.SYSTEM
            )
        except Exception as exc:
            # One thread must never abort the sweep for every other user; it is retried next sweep.
            log.error(
                "maintenance_sweep.thread_expiry_error",
                todo_id=todo.id,
                user_id=todo.user_id,
                error_type=type(exc).__name__,
            )
            continue
        if completed:
            closed += 1
    return closed


async def _normalize_recent_canvases(since: datetime) -> int:
    """Cursor every tracked todo written since since, active or completed, through canvas normalization.

    Normalization is idempotent, so the overlap between runs is safe.
    """
    migrated = 0
    after_id: str | None = None
    while True:
        page = await todo_repository.page_tracked_changed_since(
            since, limit=_MIGRATION_PAGE_SIZE, after_id=after_id
        )
        if not page:
            break
        migrated += await _normalize_stored_canvases(page)
        if len(page) < _MIGRATION_PAGE_SIZE:
            break
        after_id = page[-1].id
    return migrated


async def _normalize_stored_canvases(todos: list[TodoDocument]) -> int:
    """Offer every scanned todo to canvas normalization."""
    migrated = 0
    for todo in todos:
        try:
            if await tracked_todo_service.normalize_stored_canvas(todo):
                migrated += 1
        except Exception as exc:
            log.warning(
                "maintenance_sweep.canvas_normalization_failed",
                todo_id=todo.id,
                error_type=type(exc).__name__,
                error=str(exc),
            )
    return migrated


async def _classify_tracked_todos(
    pool: ArqRedis, now: datetime, todos: list[TodoDocument]
) -> tuple[list[TodoDocument], list[TodoDocument], list[TodoDocument]]:
    """Bucket active tracked todos into expired/overdue/dormant tiers.

    Todos still inside their notification backoff are skipped. Each tier is capped
    at 20 entries per sweep.
    """
    expired: list[TodoDocument] = []
    overdue: list[TodoDocument] = []
    dormant: list[TodoDocument] = []

    for todo in todos:
        # Skip todos still inside their (escalating) notification backoff.
        if await pool.exists(_cooldown_key(todo.id)):
            continue

        if has_expired(todo, now) and not is_mail_thread(todo):
            expired.append(todo)
        elif todo.due_date and todo.due_date <= now and not _has_upcoming_schedule(todo, now):
            overdue.append(todo)
        elif _is_dormant(todo, now):
            dormant.append(todo)

    # Cap at 20 per tier per sweep
    return expired[:20], overdue[:20], dormant[:20]


async def _process_expired(
    expired: list[TodoDocument],
    pool: ArqRedis,
    health_checks_used: dict[str, int],
) -> tuple[int, int]:
    """Run the health-check agent on expired todos; archive or notify each.

    Returns (archived_count, notified_count).
    """
    archived = 0
    notified_expired = 0
    for todo in expired:
        uid = todo.user_id
        if health_checks_used.get(uid, 0) >= MAX_HEALTH_CHECKS_PER_USER:
            continue
        # Counted before the call: a failed check has still spent the budget.
        health_checks_used[uid] = health_checks_used.get(uid, 0) + 1
        try:
            result = await _health_check_expired(todo, pool)
        except Exception as exc:
            # One todo must never abort the sweep for every other user: an
            # oversized canvas once raised here and killed the whole cron. No
            # cooldown was consumed, so this todo is retried next sweep.
            log.error(
                "maintenance_sweep.expired_health_check_error",
                todo_id=todo.id,
                user_id=uid,
                error_type=type(exc).__name__,
            )
            continue
        if result == "archived":
            archived += 1
        elif result == "notified":
            notified_expired += 1
    return archived, notified_expired


async def _process_overdue(
    overdue: list[TodoDocument],
    pool: ArqRedis,
) -> int:
    """Send an individual notification for each overdue todo. Returns notified count."""
    notified_overdue = 0
    for todo in overdue:
        uid = todo.user_id
        try:
            notified = await _notify_overdue(todo, pool)
        except Exception as exc:
            # Same containment as the health-check tiers: one todo's failure
            # cannot cost every other user their sweep.
            log.error(
                "maintenance_sweep.overdue_error",
                todo_id=todo.id,
                user_id=uid,
                error_type=type(exc).__name__,
            )
            continue
        if notified:
            notified_overdue += 1
    return notified_overdue


async def _process_dormant(
    dormant: list[TodoDocument],
    pool: ArqRedis,
    health_checks_used: dict[str, int],
) -> tuple[int, list[TodoDocument]]:
    """Re-queue dormant todos via the agent, else collect them for the digest.

    Applies the escalating backoff once per surviving todo and drops any now muted.
    Returns (requeued_count, needs_attention_todos).
    """
    requeued = 0
    # Collect dormant todos that need human attention, then apply the
    # escalating backoff once per todo and drop any that are now muted.
    needs_attention_candidates: list[TodoDocument] = []
    for todo in dormant:
        uid = todo.user_id
        if health_checks_used.get(uid, 0) >= MAX_HEALTH_CHECKS_PER_USER:
            needs_attention_candidates.append(todo)
            continue
        # Counted before the call: a failed check has still spent the budget.
        health_checks_used[uid] = health_checks_used.get(uid, 0) + 1
        try:
            result = await _health_check_dormant(todo, pool)
        except Exception as exc:
            # One todo must never abort the sweep for others (an oversized canvas
            # once did). It keeps its cooldown-free state and retries next sweep
            # rather than being digested on a check that failed.
            log.error(
                "maintenance_sweep.dormant_health_check_error",
                todo_id=todo.id,
                user_id=uid,
                error_type=type(exc).__name__,
            )
            continue
        if result == "requeued":
            requeued += 1
        else:
            needs_attention_candidates.append(todo)

    needs_attention_todos: list[TodoDocument] = []
    for todo in needs_attention_candidates:
        if await _register_notification(pool, todo.id):
            needs_attention_todos.append(todo)

    return requeued, needs_attention_todos


def _has_upcoming_schedule(todo: TodoDocument, now: datetime) -> bool:
    """Return True if the todo has a genuine upcoming execution.

    A recurring todo with a stale scheduled_at (>2 days old) is NOT considered
    to have an upcoming schedule: it's likely orphaned.
    """
    scheduled_at = todo.scheduled_at
    if scheduled_at and scheduled_at > now:
        return True

    # Recurrence alone doesn't count if the last scheduled_at is stale
    if todo.recurrence:
        if scheduled_at:
            days_since_scheduled = (now - scheduled_at).days
            if days_since_scheduled <= 2:
                # Recently executed recurring todo: next run is coming
                return True
        # Recurrence set but scheduled_at is missing or stale: orphaned
        return False

    return False


def _is_dormant(todo: TodoDocument, now: datetime) -> bool:
    """Return True if the todo has been idle for more than DORMANT_DAYS.

    Also requires no upcoming schedule and no blocking label — unless that
    label has sat past WAITING_LABEL_MAX_DAYS, at which point it's stuck and
    should surface anyway.
    """
    activity_at = todo.activity_at
    if not activity_at:
        return False

    idle_days = (now - activity_at).days
    if idle_days <= DORMANT_DAYS:
        return False

    if _has_upcoming_schedule(todo, now):
        return False

    blocking = BLOCKING_LABELS.intersection(todo.labels)
    if not blocking:
        return True

    # Blocking label present: only surface if it has been stuck too long
    # Use idle_days as proxy for label age (label changes move activity_at)
    return idle_days > WAITING_LABEL_MAX_DAYS


async def _health_check_expired(todo: TodoDocument, pool: ArqRedis) -> ExpiredOutcome:
    """
    Run a health-check agent call for an expired todo.

    Returns "archived" if the agent decides it expired cleanly, "notified" if a
    notification was sent, or "muted" when the escalating backoff is exhausted.
    """
    todo_id = todo.id
    user_id = todo.user_id
    title = todo.title

    canvas = bounded_canvas(await _read_canvas(todo))

    prompt = (
        f"A tracked todo has expired.\n"
        f"Title: {title}\n"
        f"Canvas:\n{canvas}\n\n"
        "Did this expire cleanly (i.e. no further action is needed)? "
        f"{HEALTH_CHECK_VERDICT_ONLY} Respond with exactly one of:\n"
        "ARCHIVE: <brief reason>\n"
        "NOTIFY: <message to send to the user>"
    )

    response = await _health_check_verdict(user_id, prompt)

    if response.startswith("ARCHIVE:"):
        reason = response[len("ARCHIVE:") :].strip()
        await tracked_todo_service.archive_tracked_todo(todo_id, user_id, reason)
        # Archived todos leave the active set; a short cooldown just avoids a
        # redundant re-scan before the archive propagates.
        await _set_cooldown(pool, todo_id, NOTIFICATION_BACKOFF_DAYS[0])
        log.info("maintenance_sweep.expired_archived", todo_id=todo_id, reason=reason)
        return "archived"

    # Default: notify, subject to the escalating backoff.
    if not await _register_notification(pool, todo_id):
        log.info("maintenance_sweep.expired_muted", todo_id=todo_id)
        return "muted"

    finding = response[len("NOTIFY:") :].strip() if response.startswith("NOTIFY:") else response
    await _tell_about_todo(
        user_id,
        todo_id,
        TodoAttention(todo=title, state=TodoState.EXPIRED, finding=finding or None),
    )
    await record_todo_activity(
        todo_id, user_id, TodoActivityEvent.MAINTENANCE, {"told": TodoState.EXPIRED}
    )
    log.info("maintenance_sweep.expired_notified", todo_id=todo_id)
    return "notified"


async def _health_check_dormant(todo: TodoDocument, pool: ArqRedis) -> DormantOutcome:
    """
    Run a health-check agent call for a dormant todo.

    Returns "requeued" if the agent identifies a clear next action,
    "needs_attention" otherwise (will be bundled into the digest).
    """
    todo_id = todo.id
    user_id = todo.user_id
    title = todo.title
    activity_at = todo.activity_at
    now = datetime.now(UTC)

    idle_days = (now - activity_at).days if activity_at else DORMANT_DAYS

    canvas = bounded_canvas(await _read_canvas(todo))

    prompt = (
        f"A tracked todo has been dormant for {idle_days} days.\n"
        f"Title: {title}\n"
        f"Canvas:\n{canvas}\n\n"
        "Is there a clear, concrete next action that can be taken right now? "
        f"{HEALTH_CHECK_VERDICT_ONLY} Respond with exactly one of:\n"
        "EXECUTE: <specific action to perform immediately>\n"
        "NEEDS_ATTENTION: <brief summary of why this needs human review>"
    )

    response = await _health_check_verdict(user_id, prompt)

    if response.startswith("EXECUTE:"):
        jitter_seconds = random.randint(10, 120)  # nosec B311  # NOSONAR python:S2245: non-crypto scheduling jitter
        scheduled_at = now + timedelta(seconds=jitter_seconds)
        # Stored first: the run drops a fire its todo's scheduled_at doesn't name,
        # and the safety net can only recover a job whose time is on the todo.
        await todo_repository.update(
            todo_id, user_id=user_id, update=TodoUpdate(scheduled_at=scheduled_at)
        )
        await schedule_execution(todo_id, scheduled_at)
        action = response[len("EXECUTE:") :].strip()
        await record_todo_activity(
            todo_id,
            user_id,
            TodoActivityEvent.MAINTENANCE,
            {"requeued_after_idle_days": idle_days, "action": action},
        )
        # Re-queued for execution, not notified: a short cooldown avoids
        # re-processing before the scheduled run; no escalation strike consumed.
        await _set_cooldown(pool, todo_id, NOTIFICATION_BACKOFF_DAYS[0])
        log.info(
            "maintenance_sweep.dormant_requeued",
            todo_id=todo_id,
            scheduled_at=scheduled_at.isoformat(),
        )
        return "requeued"

    # The caller registers the escalating backoff for needs-attention todos
    # (so muted ones are dropped from the digest), so don't set a cooldown here.
    log.info("maintenance_sweep.dormant_needs_attention", todo_id=todo_id)
    return "needs_attention"


async def _notify_overdue(todo: TodoDocument, pool: ArqRedis) -> bool:
    """Notify about an overdue todo and label it needs-follow-up.

    Returns True if a notification was sent, False when the escalating backoff
    is exhausted and the todo is muted.
    """
    todo_id = todo.id
    user_id = todo.user_id
    title = todo.title
    due_date = todo.due_date
    now = datetime.now(UTC)

    if not await _register_notification(pool, todo_id):
        log.info("maintenance_sweep.overdue_muted", todo_id=todo_id)
        return False

    days_overdue = (now - due_date).days if due_date else 0

    await _tell_about_todo(
        user_id, todo_id, TodoAttention(todo=title, state=TodoState.OVERDUE, days=days_overdue)
    )

    # Add needs-follow-up label
    await todo_repository.add_labels(todo_id, user_id=user_id, labels=["needs-follow-up"])
    await record_todo_activity(
        todo_id,
        user_id,
        TodoActivityEvent.MAINTENANCE,
        {"told": TodoState.OVERDUE, "days_overdue": days_overdue},
    )

    log.info(
        "maintenance_sweep.overdue_notified",
        todo_id=todo_id,
        days_overdue=days_overdue,
    )
    return True


async def _send_dormant_digest(todos: list[TodoDocument]) -> None:
    """Send a single digest notification for all dormant todos that need attention."""
    if not todos:
        return

    now = datetime.now(UTC)

    # Collect user_ids: send one digest per user
    by_user: dict[str, list[TodoDocument]] = {}
    for todo in todos:
        if todo.user_id:
            by_user.setdefault(todo.user_id, []).append(todo)

    for user_id, user_todos in by_user.items():
        await _send_user_dormant_digest(user_id, user_todos, now)


async def _send_user_dormant_digest(
    user_id: str, user_todos: list[TodoDocument], now: datetime
) -> None:
    """Tell one user, in one message, about every dormant todo that needs their look."""
    facts = tuple(
        TodoAttention(
            todo=todo.title,
            state=TodoState.DORMANT,
            days=(now - todo.activity_at).days if todo.activity_at else DORMANT_DAYS,
        )
        for todo in user_todos
    )
    count = len(user_todos)
    try:
        await tell_user(
            Tell(
                id=notification_id(user_id, "dormant_digest", "", now.date().isoformat()),
                user_id=user_id,
                facts=facts,
                # Deep-link the single todo; land on the list when the message is about several.
                links=(todo_link(user_todos[0].id if count == 1 else None),),
                source=NotificationSourceEnum.BACKGROUND_JOB,
                priority=2,
                details=DormantTodosNotification(
                    kind=NotificationKind.DORMANT_TODOS, todo_count=count
                ),
            )
        )
        log.info("maintenance_sweep.dormant_digest_sent", user_id=user_id, todo_count=count)
    except Exception as exc:
        log.warning(
            "maintenance_sweep.dormant_digest_failed",
            user_id=user_id,
            error=str(exc),
        )


async def _read_canvas(todo: TodoDocument) -> str:
    """Read canvas content for the given todo. Returns empty string on failure."""
    from app.services.todo_canvas_storage import read_canvas

    user_id = todo.user_id
    todo_id = todo.id
    if not user_id or not todo_id:
        return ""

    try:
        content = await read_canvas(todo_id, user_id)
        return content or ""
    except Exception as exc:
        log.warning(
            "maintenance_sweep.canvas_read_failed",
            todo_id=todo_id,
            error=str(exc),
        )
        return ""


async def _health_check_verdict(user_id: str, prompt: str) -> str:
    """Ask a bare model, with no tools bound, for the health-check verdict and return it stripped.

    The sweep acts on the verdict itself, so the check must have no way to act:
    not the comms agent, no tool. A model failure propagates to the per-todo
    containment, which logs it and retries the todo next sweep.
    """
    response = await ainvoke_llm(
        resolve_model(),
        [HumanMessage(content=prompt)],
        label="todo_health_check",
        config=metered_config(user_id),
    )
    return cast(BaseMessage, response).text.strip()


async def _tell_about_todo(user_id: str, todo_id: str, fact: TodoAttention) -> None:
    """Tell the user about one todo that needs their look, in GAIA's words, with its page as the button."""
    try:
        await tell_user(
            Tell(
                id=notification_id(
                    user_id, "todo_health", todo_id, datetime.now(UTC).date().isoformat()
                ),
                user_id=user_id,
                facts=(fact,),
                links=(todo_link(todo_id),),
                source=NotificationSourceEnum.BACKGROUND_JOB,
                type=NotificationType.WARNING,
                details=TodoNotification(kind=NotificationKind.TODO, todo_id=todo_id),
            )
        )
    except Exception as exc:
        log.warning(
            "maintenance_sweep.notification_failed",
            todo_id=todo_id,
            error=str(exc),
        )


def _cooldown_key(todo_id: str) -> str:
    """Redis key whose presence throttles re-processing of a todo."""
    return f"gaia_maintenance_notified:{todo_id}"


def _strike_key(todo_id: str) -> str:
    """Redis key holding the escalation level (notification count) for a todo."""
    return f"gaia_maintenance_strikes:{todo_id}"


async def _set_cooldown(pool: ArqRedis, todo_id: str, days: int) -> None:
    """Throttle re-processing of a todo for days days."""
    await pool.set(_cooldown_key(todo_id), "1", ex=days * SECONDS_PER_DAY)


async def _register_notification(pool: ArqRedis, todo_id: str) -> bool:
    """Advance a todo's escalating notification backoff.

    True to send now, setting the next cooldown from NOTIFICATION_BACKOFF_DAYS;
    False once exhausted, muting for NOTIFICATION_MUTE_DAYS. The strike counter
    outlives each cooldown, resetting only after STRIKE_TTL_DAYS of silence.
    """
    strike_key = _strike_key(todo_id)
    # pool.get() is typed Any (redis-py stub); it returns str | bytes | None
    # depending on the client's decode_responses setting.
    raw = cast("str | bytes | None", await pool.get(strike_key))
    if isinstance(raw, bytes):
        raw = raw.decode()
    strike = (int(raw) + 1) if raw else 1

    if strike > len(NOTIFICATION_BACKOFF_DAYS):
        await _set_cooldown(pool, todo_id, NOTIFICATION_MUTE_DAYS)
        return False

    await pool.set(strike_key, str(strike), ex=STRIKE_TTL_DAYS * SECONDS_PER_DAY)
    await _set_cooldown(pool, todo_id, NOTIFICATION_BACKOFF_DAYS[strike - 1])
    return True
