"""
Composio webhook endpoint.

Verifies a delivery, then puts its work on the Composio queue under the delivery's id, so a
burst waits in the queue instead of on the database, and work Composio got a 200 for survives
a restart. The work itself is app.workers.tasks.composio_webhook_tasks.

Connection-lifecycle events take a separate path: they carry none of the trigger
identifiers, and their only effect is pausing the workflows that needed the dead
integration and running the shared integration expiry transition.
"""

from composio.core.models.webhook_events import WebhookEventType, is_connection_expired_event
from fastapi import APIRouter, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError

from app.config.oauth_config import get_integration_by_toolkit
from app.constants.composio_webhooks import (
    COMPOSIO_WEBHOOK_QUEUE,
    DELIVERY_ACCEPTED_KEY,
    DELIVERY_ACCEPTED_TTL,
    DELIVERY_JOB_ID,
    DISPATCH_TRIGGER_EVENT_TASK,
    EXPIRE_CONNECTION_TASK,
)
from app.constants.integrations import DEAD_CONNECTION_STATUSES
from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
from app.models.webhook_models import (
    ComposioConnectionEvent,
    ComposioWebhookAckResponse,
    ComposioWebhookEvent,
)
from app.services.composio.auth_config_resolver import integration_for_auth_config
from app.services.composio.webhook_metrics import INTEGRATION_TOKEN_REFRESH_TOTAL, WebhookOutcome
from app.services.triggers import get_handler_by_event
from app.utils.redis_utils import RedisPoolManager
from app.utils.webhook_utils import verify_composio_webhook_signature
from app.workers.queue import enqueue_worker_job
from shared.py.wide_events import log

router = APIRouter()

_DUPLICATE = ComposioWebhookAckResponse(message="Duplicate webhook ignored")


async def _accept(webhook_id: str, task: str, *args: object) -> bool:
    """Queue a delivery's work under its id; False when another copy of it is already queued.

    The id is marked accepted only once the work is queued: a delivery that failed first is
    done when Composio sends it again. A queue that cannot take it raises, so Composio does.
    """
    queued = await enqueue_worker_job(
        await RedisPoolManager.get_pool(),
        task,
        *args,
        _job_id=DELIVERY_JOB_ID.format(webhook_id=webhook_id) if webhook_id else None,
        _queue_name=COMPOSIO_WEBHOOK_QUEUE,
    )
    if queued is None:
        return False
    if webhook_id:
        await redis_cache.client.set(
            DELIVERY_ACCEPTED_KEY.format(webhook_id=webhook_id), "1", ex=DELIVERY_ACCEPTED_TTL
        )
    log.set(operation="webhook_accepted", outcome="success")
    return True


def _delivered_keys(delivered: BaseModel) -> list[str]:
    """The keys a delivery carried, declared and undeclared alike.

    ``model_fields_set`` already holds the extras on an ``extra="allow"`` model, and is
    None-free on every other config, so it is the whole answer on its own: unioning
    ``model_extra`` over it added a second source that could only ever repeat it.
    """
    return sorted(delivered.model_fields_set)


async def _handle_connection_event(webhook_id: str, body: object) -> ComposioWebhookAckResponse:
    """Route a Composio connection-lifecycle event onto the shared expiry transition.

    Always acknowledges: an envelope GAIA cannot parse, an integration it does not
    recognise, or a status that is not terminal are all logged and dropped, because
    a non-200 makes Composio redeliver the same unusable event indefinitely.
    """
    try:
        event = ComposioConnectionEvent.model_validate(body)
    except ValidationError as e:
        log.error(
            f"{LogTag.COMPOSIO} Unparseable connection event — dropped",
            event_type=WebhookEventType.CONNECTION_EXPIRED.value,
            error_type=type(e).__name__,
            error=str(e),
        )
        return ComposioWebhookAckResponse(message="Connection event not understood")

    data = event.data
    # Confirms the delivered shape against the SDK TypedDicts: keys only, never
    # data.state, which carries the account's access/refresh tokens.
    log.set_ns(
        "composio_connection",
        envelope_keys=_delivered_keys(event),
        data_keys=_delivered_keys(data),
    )
    integration = await integration_for_auth_config(
        data.auth_config.id
    ) or get_integration_by_toolkit(data.toolkit.slug)
    log.set_ns(
        "composio_connection",
        connected_account_id=data.id,
        status=data.status,
        status_reason=data.status_reason,
        toolkit=data.toolkit.slug,
        auth_config_id=data.auth_config.id,
        integration_id=integration.id if integration else None,
    )
    log.set(user={"id": data.user_id})
    refreshed = (
        WebhookOutcome.FAILED if data.status in DEAD_CONNECTION_STATUSES else WebhookOutcome.OK
    )
    INTEGRATION_TOKEN_REFRESH_TOTAL.labels(refreshed).inc()

    if integration is None:
        log.warning(
            f"{LogTag.COMPOSIO} Connection event for an unrecognised integration — dropped",
            toolkit=data.toolkit.slug,
            auth_config_id=data.auth_config.id,
        )
        return ComposioWebhookAckResponse(message="Unknown integration ignored")

    if data.status not in DEAD_CONNECTION_STATUSES:
        log.info(
            f"{LogTag.COMPOSIO} Connection event with a live status — no expiry",
            status=data.status,
            integration_id=integration.id,
        )
        return ComposioWebhookAckResponse(message="Connection status not terminal")

    if not await _accept(
        webhook_id,
        EXPIRE_CONNECTION_TASK,
        data.user_id,
        integration.id,
        data.status_reason,
        data.id,
    ):
        return _DUPLICATE
    return ComposioWebhookAckResponse(message="Connection event accepted")


@router.post("/webhook/composio")
async def webhook_composio(request: Request) -> ComposioWebhookAckResponse:
    """Handle incoming Composio webhooks — trigger messages and connection lifecycle.

    Routes events to the appropriate handler based on event type.
    Returns 200 once the work is queued; workflow matching and queueing, and the
    connection expiry transition, happen in the queue's own worker.
    """
    await verify_composio_webhook_signature(request)

    # Starlette header lookup is case-insensitive, so a case change to the name is a no-op.
    webhook_id = request.headers.get("webhook-id", "")  # pragma: no mutate
    if webhook_id and await redis_cache.client.exists(
        DELIVERY_ACCEPTED_KEY.format(webhook_id=webhook_id)
    ):
        log.info(f"{LogTag.COMPOSIO} Duplicate webhook ignored", webhook_id=webhook_id)
        return _DUPLICATE

    body = await request.json()

    # Branch on the RAW type: ComposioWebhookEvent's validator uppercases `type`
    # and requires trigger identifiers connection events don't carry, so
    # constructing it first would raise before routing.
    if is_connection_expired_event(body):
        # The handler validates the payload itself rather than trusting the SDK guard's shape.
        return await _handle_connection_event(webhook_id, body)

    if not isinstance(body, dict):
        # Composio only ever sends an object, so this is malformed. Ack anyway:
        # raising would have Composio redeliver a body it can never parse.
        log.error(
            f"{LogTag.COMPOSIO} Webhook body is not a JSON object — dropped",
            body_type=type(body).__name__,
        )
        return ComposioWebhookAckResponse(message="Webhook body not understood")

    try:
        event_data = ComposioWebhookEvent.model_validate(body)
    except ValidationError as e:
        # A delivery missing its timestamp or ids is refused, naming the fields.
        raise RequestValidationError(e.errors()) from e
    log.set(
        user={"id": event_data.user_id},
        webhook={"event_type": event_data.type, "trigger_id": event_data.trigger_id},
    )

    if not get_handler_by_event(event_data.type):
        log.debug(f"{LogTag.COMPOSIO} Unhandled webhook type", event_type=event_data.type)
        return ComposioWebhookAckResponse(message="Webhook received")

    if not await _accept(webhook_id, DISPATCH_TRIGGER_EVENT_TASK, event_data):
        return _DUPLICATE
    return ComposioWebhookAckResponse(message="Webhook accepted")
