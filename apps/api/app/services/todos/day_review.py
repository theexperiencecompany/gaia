"""The day review: one hidden todo per paying user that looks back over GAIA's own day each night.

Its contract is DAY_REVIEW_RUN_GUIDANCE and its notes are observations.md. This module makes
sure it exists, and holds the limits on the chats it wakes, which no prompt can be trusted with.
"""

from datetime import UTC, datetime
from enum import StrEnum

from app.agents.prompts.day_review_prompts import (
    DAY_REVIEW_DESCRIPTION,
    DAY_REVIEW_OBSERVATIONS_FILE,
)
from app.constants.todos import (
    DAY_REVIEW_MAX_WAKES,
    DAY_REVIEW_NIGHT_KEY,
    DAY_REVIEW_NIGHT_TTL_SECONDS,
    DAY_REVIEW_RECURRENCE,
    DAY_REVIEW_REF_ID,
    DAY_REVIEW_TITLE,
    DAY_REVIEW_WOKEN_KEY,
    DAY_REVIEW_WOKEN_TTL_SECONDS,
    PROVISION_DAY_REVIEW_TASK,
    WAKE_REVIEWED_CHAT_TASK,
)
from app.constants.workflows import WorkflowDelivery
from app.db.redis import redis_cache
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.users import user_repository
from app.decorators.entitlements import is_paid
from app.models.conversation_log_models import UserMessage
from app.models.todo_models import ExternalRef, ExternalRefSource, TodoDocument, TodoUpdate
from app.services.analytics_service import capture
from app.services.hil.their_words import THEY_DO_NOT_WRITE_IN
from app.services.quiet_hours import quiet_hours_end
from app.services.todos.errors import ExternalRefTakenError
from app.services.todos.tracked_lifecycle import schedule_execution
from app.services.tracked_todo_service import starting_canvas, tracked_todo_service
from app.utils.cron_utils import get_next_run_time
from app.utils.redis_utils import RedisPoolManager
from app.utils.timezone import Timezone
from app.workers.queue import enqueue_worker_job
from shared.py.analytics import UserId
from shared.py.analytics.catalog.todos import TodosDayReviewProvisioned
from shared.py.wide_events import log

DAY_REVIEW_REF = ExternalRef(source=ExternalRefSource.DAY_REVIEW, id=DAY_REVIEW_REF_ID)


class WakeRefusal(StrEnum):
    """Why the review may not wake a chat."""

    NOT_THEIR_CHAT = "it is not a chat the user writes in"
    SHARED_CHANNEL = "other people read that channel"
    STILL_UNANSWERED = "you woke it before and the user has written nothing there since"
    ALREADY_TONIGHT = "you already woke it tonight"
    NIGHT_IS_FULL = "you have woken as many chats as one night allows"


async def queue_day_review_provision(user_id: str) -> None:
    """Hand provision_day_review to the worker, which retries it until the review is armed."""
    await enqueue_worker_job(await RedisPoolManager.get_pool(), PROVISION_DAY_REVIEW_TASK, user_id)


async def provision_day_review(user_id: str) -> None:
    """Make sure a paying user has a scheduled day review; safe to repeat."""
    log.set_ns("day_review", operation="provision", user_id=user_id)
    if not await is_paid(user_id):
        log.set_ns("day_review", outcome="skipped_unpaid")
        return
    review = await todo_repository.find_open_by_external_ref(user_id, DAY_REVIEW_REF)
    if review is None:
        review = await _open_review(user_id, await _schedule(user_id))
    owed = TodoUpdate()
    if review.scheduled_at is None or review.scheduled_at < datetime.now(UTC):
        # A night missed while the plan was over is not owed: the next one is.
        owed = await _schedule(user_id)
    if review.observations_content is None:
        owed.observations_content = DAY_REVIEW_OBSERVATIONS_FILE
    if owed.model_fields_set:
        review = await _updated(review, owed)
    if review.scheduled_at is None:
        raise LookupError(f"Day review {review.id} has no next run after it was armed")
    # The job id dedupes an occurrence already queued; a lost job is queued again.
    await schedule_execution(review.id, review.scheduled_at)
    log.set_ns("day_review", outcome="armed", todo_id=review.id)


async def _schedule(user_id: str) -> TodoUpdate:
    hours = await user_repository.get_hours(user_id)
    if hours is None:
        raise LookupError(f"Cannot schedule a day review for unknown user {user_id}")
    timezone = Timezone.parse_strict(hours.timezone)
    return TodoUpdate(
        recurrence=DAY_REVIEW_RECURRENCE,
        scheduled_at=get_next_run_time(DAY_REVIEW_RECURRENCE, tz=timezone),
    )


async def _open_review(user_id: str, schedule: TodoUpdate) -> TodoDocument:
    """Create the review, or return the one a concurrent provisioning created."""
    try:
        created = await tracked_todo_service.create_tracked_todo(
            user_id,
            DAY_REVIEW_TITLE,
            description=DAY_REVIEW_DESCRIPTION,
            initial_canvas=starting_canvas(DAY_REVIEW_TITLE),
            external_ref=DAY_REVIEW_REF,
            delivery=WorkflowDelivery.SILENT,
            schedule=schedule,
            reads_only_from_apps=True,
        )
    except ExternalRefTakenError as taken:
        return taken.existing
    capture(UserId(user_id), TodosDayReviewProvisioned())
    review = await todo_repository.get(created.todo.id, user_id=user_id)
    if review is None:
        raise LookupError(f"Day review {created.todo.id} vanished right after it was created")
    return review


async def _updated(review: TodoDocument, update: TodoUpdate) -> TodoDocument:
    updated = await todo_repository.update(review.id, user_id=review.user_id, update=update)
    if updated is None:
        raise LookupError(f"Day review {review.id} vanished while it was being provisioned")
    return updated


async def is_day_review(todo_id: str | None, user_id: str) -> bool:
    """Return whether the todo is the user's day review."""
    todo = await todo_repository.get(todo_id, user_id=user_id) if todo_id else None
    return todo is not None and todo.external_ref == DAY_REVIEW_REF


async def wake_refusal(user_id: str, conversation_id: str) -> WakeRefusal | None:
    """Return why the chat may not be woken at all, whatever tonight's count; None when it may."""
    source = await conversation_repository.get_source(conversation_id, user_id=user_id)
    if (
        source is None
        or source in THEY_DO_NOT_WRITE_IN
        or await conversation_repository.get_todo_id(conversation_id, user_id=user_id)
    ):
        return WakeRefusal.NOT_THEIR_CHAT
    session = await bot_session_repository.get_by_conversation_id(conversation_id)
    if session is not None and session.channel_id not in (None, session.platform_user_id):
        return WakeRefusal.SHARED_CHANNEL
    woken_at = await redis_cache.client.get(
        DAY_REVIEW_WOKEN_KEY.format(conversation_id=conversation_id)
    )
    if woken_at is None:
        return None
    since = await conversation_log_repository.read_log(
        conversation_id, user_id=user_id, after_seq=int(woken_at)
    )
    wrote = any(isinstance(logged.entry, UserMessage) for logged in since or ())
    return None if wrote else WakeRefusal.STILL_UNANSWERED


async def schedule_wake(user_id: str, conversation_id: str, message: str) -> WakeRefusal | None:
    """Queue the chat's wake for the user's morning, within the night's limit; return a refusal instead."""
    if refusal := await wake_refusal(user_id, conversation_id):
        return refusal
    if refusal := await _take_tonights_place(user_id, conversation_id):
        return refusal
    try:
        await enqueue_worker_job(
            await RedisPoolManager.get_pool(),
            WAKE_REVIEWED_CHAT_TASK,
            user_id,
            conversation_id,
            message,
            _defer_until=await quiet_hours_end(user_id, or_default=True),
        )
    except Exception:
        # Not queued, it must not hold one of the night's places against the retry.
        await redis_cache.client.srem(DAY_REVIEW_NIGHT_KEY.format(user_id=user_id), conversation_id)
        raise
    return None


async def _take_tonights_place(user_id: str, conversation_id: str) -> WakeRefusal | None:
    key = DAY_REVIEW_NIGHT_KEY.format(user_id=user_id)
    client = redis_cache.client
    if not await client.sadd(key, conversation_id):
        return WakeRefusal.ALREADY_TONIGHT
    await client.expire(key, DAY_REVIEW_NIGHT_TTL_SECONDS)
    if len(await client.smembers(key)) > DAY_REVIEW_MAX_WAKES:
        await client.srem(key, conversation_id)
        return WakeRefusal.NIGHT_IS_FULL
    return None


async def mark_woken(user_id: str, conversation_id: str) -> None:
    """Remember where the chat's log ends as it is woken, so only the user writing there opens it again."""
    head = await conversation_repository.log_head(conversation_id, user_id=user_id)
    await redis_cache.client.set(
        DAY_REVIEW_WOKEN_KEY.format(conversation_id=conversation_id),
        str(head),
        ex=DAY_REVIEW_WOKEN_TTL_SECONDS,
    )
