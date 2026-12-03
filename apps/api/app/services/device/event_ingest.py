"""Ingest of what a paired phone reports over the tunnel: its events and its hello metadata.

An event is validated, checked against the device's grants, deduped on the
phone's own id, OTP-redacted and dispatched to the tracked todos subscribed to
it. The phone keeps an event until the server acks it, so ack is True once the
server is done with the event, delivered or already seen, and False when it
refused it.
"""

from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from redis.exceptions import RedisError
from sqlalchemy import update

from app.constants.device_bridge import (
    CAPABILITY_SMS_OTP,
    DEVICE_CAPABILITY_STATUS_MAX_ENTRIES,
    DEVICE_CAPABILITY_STATUS_MAX_LENGTH,
    DEVICE_EVENT_DEDUPE_PREFIX,
    DEVICE_EVENT_DEDUPE_TTL_SECONDS,
    DEVICE_EVENT_ID_MAX_LENGTH,
    DEVICE_EVENT_OCCURRED_AT_KEY,
    DEVICE_EVENT_OCCURRED_AT_MAX_LENGTH,
    DEVICE_PLATFORM_MAX_LENGTH,
)
from app.constants.integrations import EVENT_ACCOUNT_ID_KEY
from app.constants.log_tags import LogTag
from app.db.postgresql import get_db_session
from app.db.redis import redis_cache
from app.models.device import Device
from app.services.device.bridge import BridgeFrame
from app.services.device.device_service import invalidate_device_manifest
from app.services.device.grants import list_device_grants
from app.services.device.redaction import redact_device_value
from app.services.triggers.subscription_dispatch import dispatch_to_subscribed_todos
from shared.py.device.capabilities import ANDROID_EVENT_TYPES, grant_key_for_event
from shared.py.wide_events import log


class EventRejection(StrEnum):
    """Why an event was refused instead of dispatched."""

    INVALID_FRAME = "invalid_frame"
    UNKNOWN_TYPE = "unknown_type"
    NOT_GRANTED = "not_granted"


class EventIngestResult(NamedTuple):
    """What ingesting one event did: whether to ack it, how many todo actions it fired, and why not."""

    ack: bool
    dispatched: int = 0
    deduplicated: bool = False
    reason: EventRejection | None = None


class DeviceEventFrame(BaseModel):
    """The fields of an ``event`` frame the server relies on."""

    model_config = ConfigDict(strict=True)

    id: str = Field(min_length=1, max_length=DEVICE_EVENT_ID_MAX_LENGTH)
    type: str
    occurred_at: str | None = Field(default=None, max_length=DEVICE_EVENT_OCCURRED_AT_MAX_LENGTH)
    data: Mapping[str, object] = Field(default_factory=dict)


class HelloMetadata(BaseModel):
    """What a hello frame reports about the device itself; each part is optional (older daemons omit it)."""

    model_config = ConfigDict(strict=True)

    platform: str | None = Field(default=None, min_length=1, max_length=DEVICE_PLATFORM_MAX_LENGTH)
    capability_status: (
        dict[
            Annotated[str, StringConstraints(max_length=DEVICE_CAPABILITY_STATUS_MAX_LENGTH)],
            Annotated[str, StringConstraints(max_length=DEVICE_CAPABILITY_STATUS_MAX_LENGTH)],
        ]
        | None
    ) = Field(default=None, max_length=DEVICE_CAPABILITY_STATUS_MAX_ENTRIES)


def _dedupe_key(device_id: str, event_id: str) -> str:
    return f"{DEVICE_EVENT_DEDUPE_PREFIX}{device_id}:{event_id}"


async def _claim_event(device_id: str, event_id: str) -> bool:
    """Take the event's one delivery; False when this id was already seen.

    Redis down delivers anyway, as the subscription cooldown does: a duplicate
    action is recoverable, a missed event is not.
    """
    client = redis_cache.redis
    if client is None:
        log.warning(f"{LogTag.API} Redis unavailable, device event dedupe skipped")
        return True
    try:
        claimed = await client.set(
            _dedupe_key(device_id, event_id),
            "1",  # pragma: no mutate -- only the key's presence is read
            nx=True,
            ex=DEVICE_EVENT_DEDUPE_TTL_SECONDS,
        )
    except (RedisError, OSError) as e:
        log.warning(
            f"{LogTag.API} Redis write failed, device event dedupe skipped",
            error=str(e),
            error_type=type(e).__name__,
        )
        return True
    return bool(claimed)


async def _release_event(device_id: str, event_id: str) -> None:
    """Give the claim back so the phone's resend of an event that failed to dispatch is not deduped away."""
    client = redis_cache.redis
    if client is None:
        return
    try:
        await client.delete(_dedupe_key(device_id, event_id))
    except (RedisError, OSError) as e:
        log.error(
            f"{LogTag.API} Failed to release device event claim; its resend will be dropped as a duplicate",
            device_id=device_id,
            error=str(e),
            error_type=type(e).__name__,
        )


def _reject(device_id: str, reason: EventRejection, **context: object) -> EventIngestResult:
    log.warning(
        f"{LogTag.API} Device event refused",
        device_id=device_id,
        reason=reason.value,
        **context,
    )
    return EventIngestResult(ack=False, reason=reason)


async def ingest_device_event(
    device_id: str, user_id: str, frame: BridgeFrame
) -> EventIngestResult:
    """Validate, dedupe, redact and dispatch one phone event to the todos subscribed to it."""
    try:
        event = DeviceEventFrame.model_validate(frame)
    except ValueError as e:
        return _reject(device_id, EventRejection.INVALID_FRAME, error=str(e))
    if event.type not in ANDROID_EVENT_TYPES:
        return _reject(device_id, EventRejection.UNKNOWN_TYPE, event_type=event.type)

    grants = await list_device_grants(device_id)
    if grant_key_for_event(event.type) not in grants:
        return _reject(device_id, EventRejection.NOT_GRANTED, event_type=event.type)

    if not await _claim_event(device_id, event.id):
        log.info(
            f"{LogTag.API} Device event already ingested",
            device_id=device_id,
            event_type=event.type,
        )
        return EventIngestResult(ack=True, deduplicated=True)

    allow_otp = CAPABILITY_SMS_OTP in grants
    payload: dict[str, object] = {
        key: redact_device_value(value, allow_otp=allow_otp) for key, value in event.data.items()
    }
    payload[EVENT_ACCOUNT_ID_KEY] = device_id
    if event.occurred_at is not None:
        payload[DEVICE_EVENT_OCCURRED_AT_KEY] = event.occurred_at
    try:
        dispatched = await dispatch_to_subscribed_todos(event.type, None, user_id, payload)
    except Exception:
        await _release_event(device_id, event.id)
        raise

    log.info(
        f"{LogTag.API} Device event dispatched",
        device_id=device_id,
        event_type=event.type,
        dispatched=dispatched,
    )
    return EventIngestResult(ack=True, dispatched=dispatched)


async def persist_hello_metadata(
    device_id: str,
    user_id: str,
    capability_status: dict[str, str] | None,
    platform: str | None,
) -> None:
    """Store the platform and capability status a hello reported; a part it omitted is left as it was."""
    values: dict[str, object] = {}
    if platform is not None:
        values["platform"] = platform
    if capability_status is not None:
        values["capability_status"] = capability_status
    if not values:
        return
    async with get_db_session() as session:
        await session.execute(
            update(Device).where(Device.id == device_id, Device.user_id == user_id).values(**values)
        )
        await session.commit()
    await invalidate_device_manifest(user_id)
