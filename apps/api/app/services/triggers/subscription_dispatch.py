"""Fan a fired Composio trigger out to the tracked todos subscribed to it.

Called from TriggerHandler.process_event before the no-matching-workflow
short-circuit, because an event with no workflow can still have a todo waiting on
it — and today that event is dropped.

Resolution mirrors GmailTriggerHandler.find_workflows and runs both
strategies, for the same reason it does: per-resource triggers are found by the
Composio instance id on the webhook, while account-level triggers (Gmail) have no
instance to register and can only be found by user and trigger name. A lookup on
instance ids alone finds nothing for Gmail, which is the entire reply-watching
case.
"""

import asyncio
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import json

from pydantic import ValidationError
from redis.exceptions import RedisError

from app.constants.integrations import EVENT_ACCOUNT_ID_KEY
from app.constants.notifications import NotificationKind
from app.constants.todos import (
    BLOCKING_LABELS,
    EXECUTE_TRACKED_TODO_TASK,
    TodoActivityEvent,
    TodoCompleter,
)
from app.constants.trigger_gates import GateOwner
from app.db.redis import redis_cache
from app.db.repositories.todos import todo_repository
from app.models.composio_schemas.google_calendar import GoogleCalendarEventStartingSoonPayload
from app.models.notification.details_models import TodoTriggerFiredNotification
from app.models.notification.notification_models import (
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    notification_id,
)
from app.models.todo_models import ExternalRefSource, TodoDocument, TodoUpdate
from app.models.trigger_subscription_models import (
    ConditionOperator,
    SubscriptionAction,
    TriggerOrigin,
    TriggerSubscription,
    TriggerSubscriptionStatus,
)
from app.services.analytics_service import capture
from app.services.calendar.packet import (
    PacketContext,
    classification_from_canvas,
    deliver_calendar_packet,
)
from app.services.canvas_markdown import brief_lines_from_canvas
from app.services.notification_service import notification_service
from app.services.todo_activity import record_todo_activity
from app.services.todos.todo_notifications import todo_redirect_action
from app.services.tracked_todo_service import tracked_todo_service
from app.services.triggers.condition_matching import conditions_match, resolve_payload_value
from app.services.triggers.subscription_lifetime import claim_fire, release_fire
from app.services.triggers.subscription_service import unregister_subscription
from app.services.triggers.todo_trigger_window import (
    TODO_TRIGGER_WINDOW_CLAIMED,
    buffer_todo_trigger_event,
    buffer_todo_trigger_event_until,
    held_todo_trigger_events,
    trigger_window,
)
from app.services.triggers.trigger_gate import (
    GateBypass,
    GatedJob,
    GateHold,
    GateRun,
    GateSkip,
    automation_text,
    decide_gate,
)
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.analytics import UserId
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.catalog.todos import TodosTriggerFired
from shared.py.analytics.context import analytics_context, worker_context
from shared.py.wide_events import log

COOLDOWN_KEY = "todo_subscription_cooldown:{subscription_id}"


async def dispatch_to_subscribed_todos(
    trigger_name: str,
    trigger_id: str | None,
    user_id: str | None,
    payload: dict[str, object],
) -> int:
    """Run every matching subscription's action, as integration-triggered work. Returns how many fired."""
    todos = await _resolve_subscribers(trigger_name, trigger_id, user_id)
    if not todos:
        return 0

    fired = 0
    for todo in todos:
        fired += await dispatch_to_todo(todo, trigger_name, trigger_id, payload)

    log.set_ns("trigger", todo_subscribers=len(todos), todo_actions_fired=fired)
    return fired


async def dispatch_to_todo(
    todo: TodoDocument,
    trigger_name: str,
    trigger_id: str | None,
    payload: dict[str, object],
) -> int:
    """Offer one event to every watch of one todo, as integration-triggered work; returns how many fired."""
    fired = 0
    with analytics_context(worker_context(Trigger.INTEGRATION_TRIGGER)):
        for subscription in todo.trigger_subscriptions:
            try:
                if await _fire_if_matching(todo, subscription, trigger_name, trigger_id, payload):
                    fired += 1
            except Exception as e:
                # One subscription's queue/notification/repository failure must not
                # strand the other matching todos in the same fan-out.
                log.error(
                    "todo_subscription.fire_failed",
                    todo_id=todo.id,
                    subscription_id=subscription.id,
                    trigger_name=trigger_name,
                    error=str(e),
                    error_type=type(e).__name__,
                    exc_info=True,
                )
    return fired


async def _resolve_subscribers(
    trigger_name: str, trigger_id: str | None, user_id: str | None
) -> list[TodoDocument]:
    """Both lookup strategies, deduped — a todo can match either way."""
    by_id = await todo_repository.find_active_by_composio_trigger(trigger_id) if trigger_id else []
    by_account = (
        await todo_repository.find_active_by_user_and_trigger(user_id, trigger_name)
        if user_id
        else []
    )

    seen: set[str] = set()
    resolved: list[TodoDocument] = []
    for todo in [*by_id, *by_account]:
        if todo.id is None or todo.id in seen:
            continue
        seen.add(todo.id)
        resolved.append(todo)
    return resolved


def _tracked_threads(todo: TodoDocument, subscription: TriggerSubscription) -> frozenset[str]:
    """Return the Gmail threads the todo owns or the subscription is pinned to."""
    pinned = {
        str(condition.value)
        for condition in subscription.conditions
        if condition.field_name == "thread_id" and condition.operator is ConditionOperator.EQUALS
    }
    ref = todo.external_ref
    if ref is not None and ref.source is ExternalRefSource.GMAIL_THREAD:
        pinned.add(ref.id)
    return frozenset(pinned)


def _event_matches(
    subscription: TriggerSubscription,
    trigger_name: str,
    trigger_id: str | None,
    payload: dict[str, object],
) -> bool:
    """Whether a live subscription wants this event: trigger, instance, account and conditions."""
    # A resource-scoped subscription must only fire for one of the instances it
    # registered — without this gate, an event from one resource would fire a
    # todo subscribed to a different one. Account-level subscriptions register no instance.
    return (
        subscription.trigger_name == trigger_name
        and (
            not subscription.composio_trigger_ids or trigger_id in subscription.composio_trigger_ids
        )
        and subscription.status is TriggerSubscriptionStatus.ACTIVE
        # Before the gate, which can cost a model call: a past deadline is the expiry job's to end.
        and not subscription.expired(datetime.now(UTC))
        and (
            subscription.account_id is None
            or payload.get(EVENT_ACCOUNT_ID_KEY) == subscription.account_id
        )
        and conditions_match(trigger_name, subscription.conditions, payload, subscription.match)
    )


@dataclass(frozen=True)
class RepeatClaim:
    """The repeat slot one event took: its subject, and when, to give it back if nothing runs."""

    subject: str | None
    at: datetime


async def _fire_if_matching(
    todo: TodoDocument,
    subscription: TriggerSubscription,
    trigger_name: str,
    trigger_id: str | None,
    payload: dict[str, object],
) -> bool:
    """Gate one subscription on trigger, instance, status, conditions and cooldown, then act."""
    if not _event_matches(subscription, trigger_name, trigger_id, payload):
        return False
    await todo_repository.note_watch_event(todo.id, subscription.id)
    # Before any window or cooldown claim: a skipped event must not burn the slot
    # the next real one needs, nor read as handled. Only an EXECUTE subscription has a gate.
    verdict = await decide_gate(
        subscription.gate,
        GatedJob(
            owner=GateOwner.TODO,
            id=subscription.id,
            user_id=todo.user_id,
            automation=automation_text(todo.title, todo.description),
            tracked_threads=_tracked_threads(todo, subscription),
        ),
        trigger_name=trigger_name,
        payload=payload,
    )
    if isinstance(verdict, GateSkip):
        return False
    repeat = await _claim_repeat(todo, subscription, payload)
    if repeat is None:
        log.info(
            "todo_subscription.repeat_suppressed", todo_id=todo.id, subscription_id=subscription.id
        )
        return False
    try:
        coalesced = await _coalesced_run(todo, subscription, verdict)
    except asyncio.CancelledError:
        # CancelledError is not an Exception, so no other handler gives this slot back.
        await asyncio.shield(_release_repeat(todo, subscription, repeat))
        raise
    except Exception:
        await _release_repeat(todo, subscription, repeat)
        raise
    if coalesced is None:
        # No run was accepted, so the account is not learned yet: leave its slot free.
        await _release_repeat(todo, subscription, repeat)
        return False
    return await _fire_keeping_repeat(
        todo, subscription, payload, coalesced=coalesced, verdict=verdict, repeat=repeat
    )


async def _coalesced_run(
    todo: TodoDocument,
    subscription: TriggerSubscription,
    verdict: GateRun | GateHold | GateBypass,
) -> bool | None:
    """Whether the action rides the next run; None when the subscription's cooldown still holds it."""
    if not isinstance(verdict, GateRun):
        # Quiet hours decide when it runs: at their end, or now because it cannot wait.
        return isinstance(verdict, GateHold)
    if subscription.action is SubscriptionAction.EXECUTE:
        # A run costs an agent turn, so the todo runs once per window and an event
        # inside it rides the next run instead of being dropped.
        window = trigger_window(todo)
        return not await _claim_slot(
            subscription, window.key, window.seconds, TODO_TRIGGER_WINDOW_CLAIMED
        )
    if await _claim_slot(
        subscription,
        COOLDOWN_KEY.format(subscription_id=subscription.id),
        subscription.cooldown_seconds,
    ):
        return False
    log.info(
        "todo_subscription.cooldown_suppressed",
        todo_id=todo.id,
        subscription_id=subscription.id,
    )
    return None


async def _fire_keeping_repeat(
    todo: TodoDocument,
    subscription: TriggerSubscription,
    payload: dict[str, object],
    *,
    coalesced: bool,
    verdict: GateRun | GateHold | GateBypass,
    repeat: RepeatClaim,
) -> bool:
    """Run the accepted action; give the repeat slot back when nothing was accepted to run."""
    try:
        fired = await fire_subscription(
            todo, subscription, payload, coalesced=coalesced, verdict=verdict
        )
    except asyncio.CancelledError as cancelled:
        if getattr(cancelled, "_event_buffered", False):
            raise
        await asyncio.shield(_release_repeat(todo, subscription, repeat))
        raise
    except Exception:
        await _release_repeat(todo, subscription, repeat)
        raise
    if not fired:
        await _release_repeat(todo, subscription, repeat)
    return fired


async def fire_subscription(
    todo: TodoDocument,
    subscription: TriggerSubscription,
    payload: dict[str, object],
    *,
    coalesced: bool = False,
    verdict: GateRun | GateHold | GateBypass = GateRun(),
) -> bool:
    """Count the fire and run the action for an event already matched; False when the watch is spent.

    A held verdict runs it when the user's quiet hours end; a bypass runs it now. The
    fire that spends max_fires deletes the watch once its action has run; a failed
    action gives its fire back, so the watch stays for the next event.
    """
    claim = await claim_fire(todo, subscription)
    if claim is None:
        return False
    try:
        await _perform_action(
            todo,
            subscription,
            payload,
            coalesced=coalesced,
            verdict=verdict,
            final_fire=claim.final,
        )
    except Exception:
        await release_fire(todo, subscription, claim)
        raise
    if claim.final:
        await unregister_subscription(
            todo.id, todo.user_id, subscription.id, reason="its last fire was used"
        )
    # After the action, not on arrival: an event that was filtered out or
    # suppressed by cooldown is not a fire, and counting it as one would make
    # every funnel off this event read high.
    capture(
        UserId(todo.user_id),
        TodosTriggerFired(
            trigger_name=subscription.trigger_name,
            action=subscription.action.value,
            resolution=subscription.resolution.value,
            condition_count=len(subscription.conditions),
            coalesced=coalesced,
            final_fire=claim.final,
        ),
    )
    return True


async def _claim_repeat(
    todo: TodoDocument, subscription: TriggerSubscription, payload: dict[str, object]
) -> RepeatClaim | None:
    """Take the slot of the event's subject under the watch's repeat cooldown; None when it is held.

    Kept in Postgres, not Redis: a hold that spans days must outlive a cache
    flush, and a write that fails raises rather than letting the repeat through.
    """
    repeat = subscription.repeat_cooldown
    now = datetime.now(UTC)
    if repeat is None:
        # No slot to give back, so `at` is never read; excluding it keeps a mutation of a
        # field this branch does not use from being reported as a survivor.
        return RepeatClaim(subject=None, at=now)  # pragma: no mutate — equivalent
    subject = hashlib.sha256(
        json.dumps(
            [resolve_payload_value(payload, name) for name in repeat.key_fields], default=str
        ).encode()
    ).hexdigest()
    claimed = await todo_repository.claim_subscription_repeat(
        todo.id,
        user_id=todo.user_id,
        subscription_id=subscription.id,
        subject=subject,
        now=now,
        holds_off=timedelta(seconds=repeat.seconds),
    )
    return RepeatClaim(subject=subject, at=now) if claimed else None


async def _release_repeat(
    todo: TodoDocument, subscription: TriggerSubscription, repeat: RepeatClaim
) -> None:
    """Give back the slot this event took; a subject a newer event claimed meanwhile keeps its own."""
    if repeat.subject is None:
        return
    await todo_repository.release_subscription_repeat(
        todo.id,
        user_id=todo.user_id,
        subscription_id=subscription.id,
        subject=repeat.subject,
        claimed_at=repeat.at,
    )


async def _claim_slot(
    subscription: TriggerSubscription, key: str, seconds: int, value: str = "1"
) -> bool:
    """Take a cooldown or trigger-window slot for seconds, or report it is still held.

    Set-if-absent rather than read-then-write: two events for one subscription
    can arrive in the same second, and a read-then-write would let both
    through. The key is written when the action is about to run, not on mere
    arrival, so a filtered-out event doesn't burn the window.
    """
    if seconds <= 0:
        return True
    client = redis_cache.redis
    if client is None:
        # Redis down: fire rather than suppress. A duplicate action is recoverable;
        # a missed reply-watch is the failure this whole feature exists to prevent.
        log.warning("todo_subscription.cooldown_unavailable", subscription_id=subscription.id)
        return True
    try:
        claimed = await client.set(key, value, nx=True, ex=seconds)
    except (RedisError, OSError) as e:
        log.warning(
            "todo_subscription.cooldown_unavailable",
            subscription_id=subscription.id,
            error=str(e),
            error_type=type(e).__name__,
        )
        return True
    return bool(claimed)


def _fire_note(verdict: GateRun | GateHold | GateBypass, *, coalesced: bool) -> str:
    """Say when the fired action runs, for the trigger_fired activity line."""
    match verdict:
        case GateHold():
            return "; held until your quiet hours end"
        case GateBypass():
            return f". {verdict.stamp.summary}"
        case GateRun():
            return "; held for the todo's next run" if coalesced else ""


async def _perform_action(
    todo: TodoDocument,
    subscription: TriggerSubscription,
    payload: dict[str, object],
    *,
    coalesced: bool,
    verdict: GateRun | GateHold | GateBypass,
    final_fire: bool,
) -> None:
    log.set(
        component="trigger_subscription",
        operation="fire",
        todo_id=todo.id,
        subscription_id=subscription.id,
        trigger_name=subscription.trigger_name,
        subscription_action=subscription.action.value,
        coalesced=coalesced,
        final_fire=final_fire,
    )
    note = _fire_note(verdict, coalesced=coalesced)
    await record_todo_activity(
        todo.id,
        todo.user_id,
        TodoActivityEvent.TRIGGER_FIRED,
        f"{subscription.trigger_name} matched; action: {subscription.action.value}{note}",
    )
    try:
        match subscription.action:
            case SubscriptionAction.EXECUTE:
                await _execute(
                    todo,
                    subscription,
                    payload,
                    coalesced=coalesced,
                    verdict=verdict,
                    final_fire=final_fire,
                )
            case SubscriptionAction.NOTIFY:
                await _notify(todo, subscription, payload)
            case SubscriptionAction.COMPLETE:
                await _complete(todo, subscription)
            case SubscriptionAction.UNBLOCK:
                await _unblock(todo, subscription, payload)
    except Exception as e:
        # The fire is already on the timeline; without this it reads as if the action ran.
        await record_todo_activity(
            todo.id,
            todo.user_id,
            TodoActivityEvent.TRIGGER_ACTION_FAILED,
            f"{subscription.action.value} failed: {type(e).__name__}",
        )
        raise


async def _buffered_or_accepted(
    todo_id: str, origin: TriggerOrigin, buffered: Awaitable[bool]
) -> bool:
    """Buffer one event, naming cancellation that landed after the buffer stored it as accepted.

    The repeat-claim release on cancellation must not undo this: a redelivery would buffer
    a second copy of an event the drain already holds.
    """
    try:
        return await buffered
    except asyncio.CancelledError as cancelled:
        held = await asyncio.shield(held_todo_trigger_events(todo_id))
        if any(
            event.subscription_id == origin.subscription_id and event.payload == origin.payload
            for event in held
        ):
            # Accepted: the buffer already holds this event, so its repeat claim stays.
            object.__setattr__(cancelled, "_event_buffered", True)
        raise


async def _execute(
    todo: TodoDocument,
    subscription: TriggerSubscription,
    payload: dict[str, object],
    *,
    coalesced: bool,
    verdict: GateRun | GateHold | GateBypass,
    final_fire: bool,
) -> None:
    """Run the todo now, stamped with where it came from, or hold the event for a later run.

    A held event that cannot be buffered runs now: an extra run is recoverable,
    a lost reply is not.
    """
    origin = TriggerOrigin(
        subscription_id=subscription.id,
        trigger_name=subscription.trigger_name,
        payload=payload,
        quiet_hours_bypass=verdict.stamp if isinstance(verdict, GateBypass) else None,
        final_fire=final_fire,
    )
    if isinstance(verdict, GateHold):
        if await _buffered_or_accepted(
            todo.id, origin, buffer_todo_trigger_event_until(todo.id, origin, verdict.until)
        ):
            log.info("todo_subscription.execution_held_for_quiet_hours", todo_id=todo.id)
            return
    elif coalesced and await _buffered_or_accepted(
        todo.id, origin, buffer_todo_trigger_event(todo.id, origin)
    ):
        log.info("todo_subscription.execution_coalesced", todo_id=todo.id)
        return
    pool = await RedisPoolManager.get_pool()
    await enqueue_worker_job(pool, EXECUTE_TRACKED_TODO_TASK, todo.id, origin)
    log.info("todo_subscription.execution_enqueued", todo_id=todo.id)


async def _notify(
    todo: TodoDocument, subscription: TriggerSubscription, payload: dict[str, object]
) -> None:
    """Tell the user the event landed, once per event however often it is redelivered."""
    if _is_calendar_packet(todo, subscription):
        await _deliver_calendar_packet(todo, subscription, payload)
        return
    event = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    await notification_service.notify(
        NotificationRequest(
            id=notification_id(todo.user_id, "todo_trigger", subscription.id, event),
            user_id=todo.user_id,
            source=NotificationSourceEnum.TODO_TRIGGER,
            content=NotificationContent(
                title=f"Update on: {todo.title}",
                body=f"An event you were watching ({subscription.trigger_name}) just fired.",
                actions=[todo_redirect_action("View todo", todo.id)],
            ),
            details=TodoTriggerFiredNotification(
                kind=NotificationKind.TODO_TRIGGER_FIRED,
                todo_id=todo.id,
                subscription_id=subscription.id,
            ),
        )
    )
    log.info("todo_subscription.notified", todo_id=todo.id)


def _is_calendar_packet(todo: TodoDocument, subscription: TriggerSubscription) -> bool:
    """Whether this NOTIFY watch is a per-event todo's starting-soon packet."""
    ref = todo.external_ref
    return (
        ref is not None
        and ref.source is ExternalRefSource.CALENDAR_EVENT
        and subscription.trigger_name == "calendar_event_starting_soon"
    )


async def _deliver_calendar_packet(
    todo: TodoDocument, subscription: TriggerSubscription, payload: dict[str, object]
) -> None:
    """Deliver the T-10 (or T-24h) packet, quoting the prep brief the T-60 run wrote."""
    try:
        event = GoogleCalendarEventStartingSoonPayload.model_validate(payload)
    except ValidationError as exc:
        log.warning(
            "calendar.packet_invalid_payload",
            todo_id=todo.id,
            subscription_id=subscription.id,
            error_type=type(exc).__name__,
        )
        return
    start_at = _payload_start(event)
    if not event.event_id or start_at is None:
        log.warning(
            "calendar.packet_missing_facts",
            todo_id=todo.id,
            subscription_id=subscription.id,
        )
        return
    event_kind, packet_depth = classification_from_canvas(todo.canvas_content)
    await deliver_calendar_packet(
        PacketContext(
            user_id=todo.user_id,
            todo_id=todo.id,
            event_id=event.event_id,
            occurrence_key=f"{event.event_id}:{start_at.isoformat()}",
            lead_bucket="t24h" if event.countdown_window_minutes == 1440 else "t10",
            title=event.summary or todo.title,
            start_at=start_at,
            end_at=None,
            location=event.location,
            join_url=event.hangout_link or event.html_link,
            brief_lines=brief_lines_from_canvas(todo.canvas_content),
            event_kind=event_kind,
            packet_depth=packet_depth,
        )
    )
    log.info("todo_subscription.calendar_packet_sent", todo_id=todo.id)


def _payload_start(event: GoogleCalendarEventStartingSoonPayload) -> datetime | None:
    """Return the occurrence start from a starting-soon payload, aware like the spawner's."""
    if event.start_time:
        try:
            parsed = datetime.fromisoformat(event.start_time)
        except ValueError:
            parsed = None
        if parsed is not None:
            return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    if event.start_timestamp is not None:
        return datetime.fromtimestamp(event.start_timestamp, tz=UTC)
    return None


async def _complete(todo: TodoDocument, subscription: TriggerSubscription) -> None:
    """Complete through the ordinary path, which is idempotent and tears down."""
    if todo.id is None:
        return
    await tracked_todo_service.complete_tracked_todo(
        todo.id,
        todo.user_id,
        summary=f"Completed automatically: {subscription.trigger_name} fired.",
        by=TodoCompleter.TRIGGER,
    )
    log.info("todo_subscription.completed_todo", todo_id=todo.id)


async def _unblock(
    todo: TodoDocument, subscription: TriggerSubscription, payload: dict[str, object]
) -> None:
    """Clear the blocking labels, or degrade to notify when there are none.

    A todo that was never blocked has nothing to unblock, and silently doing
    nothing would look identical to the subscription not firing at all.
    """
    if todo.id is None:
        return
    blocking = BLOCKING_LABELS.intersection(todo.labels)
    if not blocking:
        log.info("todo_subscription.unblock_degraded_to_notify", todo_id=todo.id)
        await _notify(todo, subscription, payload)
        return

    await todo_repository.update(
        todo.id,
        user_id=todo.user_id,
        update=TodoUpdate(labels=[lbl for lbl in todo.labels if lbl not in blocking]),
    )
    log.info(
        "todo_subscription.unblocked",
        todo_id=todo.id,
        removed_labels=sorted(blocking),
        unblocked_at=datetime.now(UTC).isoformat(),
    )
