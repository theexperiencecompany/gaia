"""The work of a Composio webhook delivery, queued by its endpoint: dispatch a trigger, or expire a connection."""

import asyncio

from app.constants.integrations import WEBHOOK_TASK_TIMEOUT
from app.constants.log_tags import LogTag
from app.constants.timeline import Why
from app.models.timeline_models import Outcome, done, failed, nothing
from app.models.webhook_models import ComposioWebhookEvent
from app.services.composio.webhook_metrics import TRIGGER_WEBHOOK_TOTAL, WebhookOutcome
from app.services.integrations.integration_accounts import event_account
from app.services.integrations.integration_expiry import announce_account_expiry, expire_account
from app.services.timeline.failure import failure_of
from app.services.triggers import get_handler_by_event
from app.services.triggers.base import TriggerEventResult
from app.services.workflow.integration_pause import (
    pause_watches_for_expired_account,
    pause_workflows_for_expired_integration,
)
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


async def dispatch_trigger_event(_ctx: ArqJobContext, event_data: ComposioWebhookEvent) -> Outcome:
    """Find the workflows and todos a trigger event matches and queue them.

    A failure is logged and counted, never raised. A stopping worker's cancel does get out, so
    ARQ runs the event again on the next one.
    """
    log.set(
        user={"id": event_data.user_id},
        webhook={"event_type": event_data.type, "trigger_id": event_data.trigger_id},
    )
    handler = get_handler_by_event(event_data.type)
    if handler is None:
        raise LookupError(f"no trigger handler for {event_data.type}, though the webhook found one")
    try:
        account = await event_account(
            event_data.user_id, event_data.type, event_data.connection_nano_id
        )
        if account is not None:
            # Lets the run act on, and a watch match, the account that received the event.
            event_data.data.update(account)
        dispatched: TriggerEventResult = await asyncio.wait_for(
            handler.process_event(
                event_type=event_data.type,
                # Handlers match against trigger_config.composio_trigger_ids, which
                # stores the trigger NANO id (ti_...); matching against `trigger_id`
                # (the internal UUID) never hits, so forward the nano id.
                trigger_id=event_data.trigger_nano_id or event_data.trigger_id,
                user_id=event_data.user_id,
                data=event_data.data,
            ),
            timeout=WEBHOOK_TASK_TIMEOUT,
        )
        TRIGGER_WEBHOOK_TOTAL.labels(WebhookOutcome.OK).inc()
    except TimeoutError:
        TRIGGER_WEBHOOK_TOTAL.labels(WebhookOutcome.FAILED).inc()
        log.error(
            f"{LogTag.COMPOSIO} Webhook background processing timed out",
            timeout_s=WEBHOOK_TASK_TIMEOUT,
            event_type=event_data.type,
            user_id=event_data.user_id,
        )
        return failed(Why.TIMED_OUT, f"not sorted within {WEBHOOK_TASK_TIMEOUT} seconds")
    except Exception as e:
        TRIGGER_WEBHOOK_TOTAL.labels(WebhookOutcome.FAILED).inc()
        log.error(
            f"{LogTag.COMPOSIO} Webhook background processing failed",
            event_type=event_data.type,
            user_id=event_data.user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        return failure_of(e)
    matched, queued = dispatched["matched"], dispatched["queued"]
    if not dispatched["todos_asked"]:
        return failed(Why.OUR_ERROR, "the todos watching for this were never asked")
    if queued:
        return done(workflows=queued)
    # The todos watching for it are asked in a job of their own, which ends this as done when one runs.
    return nothing(Why.FILTERED_OUT if matched else Why.NO_MATCH, matched=matched)


async def expire_composio_connection(
    _ctx: ArqJobContext,
    user_id: str,
    integration_id: str,
    reason: str | None,
    connected_account_id: str,
) -> None:
    """Expire the account, pause what its death halts, then tell the user, inside one timeout.

    Pausing is done here because integration_expiry cannot import the workflow layer
    without closing an import cycle.
    """
    log.set(user={"id": user_id}, webhook={"integration_id": integration_id})
    try:
        async with asyncio.timeout(WEBHOOK_TASK_TIMEOUT):
            expired = await expire_account(
                user_id, integration_id, connected_account_id, trigger="webhook", reason=reason
            )
            if expired is None:
                return
            # Workflows run as the primary, so they stop with it; a todo watch stops
            # with the account it watches.
            paused = (
                await pause_workflows_for_expired_integration(user_id, integration_id)
                if expired.stops_workflows
                else []
            )
            await pause_watches_for_expired_account(
                user_id,
                integration_id,
                expired.account.id,
                integration_expired=expired.integration_expired,
            )
            await announce_account_expiry(user_id, integration_id, expired, paused, reason)
    except TimeoutError:
        log.error(
            f"{LogTag.COMPOSIO} Connection expiry processing timed out",
            timeout_s=WEBHOOK_TASK_TIMEOUT,
            user_id=user_id,
            integration_id=integration_id,
        )
