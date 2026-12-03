"""Unit tests for phone event ingest and the hello metadata writer.

Redis is a real fakeredis, so the dedupe is the real SET NX with its TTL; grants and the
todo dispatch are faked at their seams, and the metadata writer runs as SQL on SQLite.
"""

from collections.abc import AsyncIterator, Iterator
import contextlib
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis.aioredis
from pydantic import ValidationError
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.constants.device_bridge import (
    CAPABILITY_SMS_OTP,
    DEVICE_CAPABILITY_STATUS_MAX_ENTRIES,
    DEVICE_EVENT_DEDUPE_PREFIX,
    DEVICE_EVENT_DEDUPE_TTL_SECONDS,
    DEVICE_EVENT_ID_MAX_LENGTH,
    DEVICE_PLATFORM_MAX_LENGTH,
)
from app.constants.integrations import EVENT_ACCOUNT_ID_KEY
from app.db.postgresql import Base
from app.db.redis import redis_cache
from app.models.device import Device
from app.services.device.bridge import BridgeFrame
from app.services.device.event_ingest import (
    EventIngestResult,
    EventRejection,
    HelloMetadata,
    ingest_device_event,
    persist_hello_metadata,
)
from app.services.device.redaction import OTP_REDACTED_PLACEHOLDER
from shared.py.device.capabilities import grant_key_for_event

pytestmark = pytest.mark.unit

_MODULE = "app.services.device.event_ingest"
USER = "507f1f77bcf86cd799439011"
OTHER_USER = "507f1f77bcf86cd799439012"
SMS = "sms.received"
OTP_BODY = "Your OTP is 482913"
OCCURRED_AT = "2026-12-03T10:15:00Z"


def _frame(**overrides: object) -> BridgeFrame:
    base: dict[str, object] = {
        "t": "event",
        "id": "evt-1",
        "type": SMS,
        "occurred_at": OCCURRED_AT,
        "data": {"sender": "+14155550100", "body": "hello"},
    }
    return cast(BridgeFrame, {**base, **overrides})


@pytest.fixture
def grants() -> Iterator[AsyncMock]:
    with patch(f"{_MODULE}.list_device_grants", new=AsyncMock()) as mock:
        mock.return_value = {grant_key_for_event(SMS)}
        yield mock


@pytest.fixture
def dispatch() -> Iterator[AsyncMock]:
    with patch(f"{_MODULE}.dispatch_to_subscribed_todos", new=AsyncMock(return_value=2)) as mock:
        yield mock


@pytest.fixture
def logged() -> Iterator[MagicMock]:
    with patch(f"{_MODULE}.log") as mock:
        yield mock


async def test_a_granted_event_is_dispatched_with_the_device_stamped_on_it(
    fake_redis: fakeredis.aioredis.FakeRedis, grants: AsyncMock, dispatch: AsyncMock
) -> None:
    result = await ingest_device_event("d1", USER, _frame())

    assert result == EventIngestResult(ack=True, dispatched=2)
    dispatch.assert_awaited_once_with(
        SMS,
        None,
        USER,
        {
            "sender": "+14155550100",
            "body": "hello",
            EVENT_ACCOUNT_ID_KEY: "d1",
            "occurred_at": OCCURRED_AT,
        },
    )


async def test_an_event_without_occurred_at_is_dispatched_without_one(
    fake_redis: fakeredis.aioredis.FakeRedis, grants: AsyncMock, dispatch: AsyncMock
) -> None:
    await ingest_device_event("d1", USER, _frame(occurred_at=None))

    assert "occurred_at" not in dispatch.await_args.args[3]


async def test_an_unknown_event_type_is_refused_and_logged(
    fake_redis: fakeredis.aioredis.FakeRedis,
    grants: AsyncMock,
    dispatch: AsyncMock,
    logged: MagicMock,
) -> None:
    result = await ingest_device_event("d1", USER, _frame(type="sms.sent"))

    assert result == EventIngestResult(ack=False, reason=EventRejection.UNKNOWN_TYPE)
    dispatch.assert_not_awaited()
    assert logged.warning.call_args.kwargs["reason"] == "unknown_type"


async def test_an_event_without_its_grant_is_refused_and_does_not_claim_its_id(
    fake_redis: fakeredis.aioredis.FakeRedis,
    grants: AsyncMock,
    dispatch: AsyncMock,
    logged: MagicMock,
) -> None:
    grants.return_value = {grant_key_for_event("screen.on")}

    result = await ingest_device_event("d1", USER, _frame())

    assert result == EventIngestResult(ack=False, reason=EventRejection.NOT_GRANTED)
    dispatch.assert_not_awaited()
    assert await fake_redis.keys(f"{DEVICE_EVENT_DEDUPE_PREFIX}*") == []
    assert logged.warning.call_args.kwargs["reason"] == "not_granted"


async def test_a_resent_event_is_acked_but_dispatched_once(
    fake_redis: fakeredis.aioredis.FakeRedis, grants: AsyncMock, dispatch: AsyncMock
) -> None:
    first = await ingest_device_event("d1", USER, _frame())
    second = await ingest_device_event("d1", USER, _frame())

    assert first.deduplicated is False
    assert second == EventIngestResult(ack=True, deduplicated=True)
    dispatch.assert_awaited_once()


async def test_the_dedupe_key_expires_after_the_dedupe_window(
    fake_redis: fakeredis.aioredis.FakeRedis, grants: AsyncMock, dispatch: AsyncMock
) -> None:
    await ingest_device_event("d1", USER, _frame())

    (key,) = await fake_redis.keys(f"{DEVICE_EVENT_DEDUPE_PREFIX}*")
    assert 0 < await fake_redis.ttl(key) <= DEVICE_EVENT_DEDUPE_TTL_SECONDS


async def test_the_same_event_id_from_two_devices_is_two_events(
    fake_redis: fakeredis.aioredis.FakeRedis, grants: AsyncMock, dispatch: AsyncMock
) -> None:
    await ingest_device_event("d1", USER, _frame())
    result = await ingest_device_event("d2", USER, _frame())

    assert result.deduplicated is False
    assert dispatch.await_count == 2


async def test_an_otp_in_an_event_is_redacted_without_the_otp_grant(
    fake_redis: fakeredis.aioredis.FakeRedis, grants: AsyncMock, dispatch: AsyncMock
) -> None:
    await ingest_device_event("d1", USER, _frame(data={"sender": "BANK", "body": OTP_BODY}))

    body = dispatch.await_args.args[3]["body"]
    assert body == f"Your OTP is {OTP_REDACTED_PLACEHOLDER}"


async def test_an_otp_in_an_event_is_kept_with_the_otp_grant(
    fake_redis: fakeredis.aioredis.FakeRedis, grants: AsyncMock, dispatch: AsyncMock
) -> None:
    grants.return_value = {grant_key_for_event(SMS), CAPABILITY_SMS_OTP}

    await ingest_device_event("d1", USER, _frame(data={"sender": "BANK", "body": OTP_BODY}))

    assert dispatch.await_args.args[3]["body"] == OTP_BODY


@pytest.mark.parametrize(
    "overrides",
    [
        {"id": None},
        {"id": ""},
        {"id": 123},
        {"id": "x" * (DEVICE_EVENT_ID_MAX_LENGTH + 1)},
        {"type": None},
        {"type": 7},
        {"occurred_at": 1764756900},
        {"data": ["not", "a", "mapping"]},
        {"data": "text"},
    ],
    ids=lambda overrides: str(overrides)[:40],
)
async def test_an_invalid_frame_is_refused_and_logged(
    overrides: dict[str, object],
    fake_redis: fakeredis.aioredis.FakeRedis,
    grants: AsyncMock,
    dispatch: AsyncMock,
    logged: MagicMock,
) -> None:
    result = await ingest_device_event("d1", USER, _frame(**overrides))

    assert result == EventIngestResult(ack=False, reason=EventRejection.INVALID_FRAME)
    dispatch.assert_not_awaited()
    assert logged.warning.call_args.kwargs["reason"] == "invalid_frame"


async def test_a_frame_without_an_id_is_refused(
    fake_redis: fakeredis.aioredis.FakeRedis, grants: AsyncMock, dispatch: AsyncMock
) -> None:
    frame = _frame()
    del frame["id"]

    result = await ingest_device_event("d1", USER, frame)

    assert result.reason is EventRejection.INVALID_FRAME
    dispatch.assert_not_awaited()


async def test_a_failed_dispatch_raises_and_leaves_the_resend_deliverable(
    fake_redis: fakeredis.aioredis.FakeRedis, grants: AsyncMock, dispatch: AsyncMock
) -> None:
    dispatch.side_effect = [RuntimeError("mongo down"), 1]

    with pytest.raises(RuntimeError, match="mongo down"):
        await ingest_device_event("d1", USER, _frame())
    resent = await ingest_device_event("d1", USER, _frame())

    assert resent == EventIngestResult(ack=True, dispatched=1)


async def test_an_event_is_still_dispatched_when_redis_is_unavailable(
    monkeypatch: pytest.MonkeyPatch, grants: AsyncMock, dispatch: AsyncMock, logged: MagicMock
) -> None:
    monkeypatch.setattr(redis_cache, "redis", None)

    result = await ingest_device_event("d1", USER, _frame())

    assert result == EventIngestResult(ack=True, dispatched=2)
    logged.warning.assert_called_once()


@pytest.fixture
def invalidate() -> Iterator[AsyncMock]:
    with patch(f"{_MODULE}.invalidate_device_manifest", new=AsyncMock()) as mock:
        yield mock


@pytest.fixture
async def session_maker(invalidate: AsyncMock) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=[Device.__table__]))
    maker = async_sessionmaker(engine, expire_on_commit=False)

    @contextlib.asynccontextmanager
    async def _cm() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session

    with patch(f"{_MODULE}.get_db_session", _cm):
        yield maker
    await engine.dispose()


async def _device(maker: async_sessionmaker[AsyncSession], device_id: str = "d1") -> Device:
    async with maker() as session:
        session.add(
            Device(
                id=device_id,
                user_id=USER,
                name=device_id,
                platform="darwin",
                capability_status={"sms_read": "ready"},
                refresh_token_hash="h",
            )
        )
        await session.commit()
    return await _read(maker, device_id)


async def _read(maker: async_sessionmaker[AsyncSession], device_id: str = "d1") -> Device:
    async with maker() as session:
        return (await session.execute(select(Device).where(Device.id == device_id))).scalar_one()


async def test_hello_metadata_is_stored_on_the_device_row(
    session_maker: async_sessionmaker[AsyncSession],
    invalidate: AsyncMock,
) -> None:
    await _device(session_maker)

    await persist_hello_metadata("d1", USER, {"sms_read": "needs_setup:sms_permission"}, "android")

    device = await _read(session_maker)
    assert device.platform == "android"
    assert device.capability_status == {"sms_read": "needs_setup:sms_permission"}
    invalidate.assert_awaited_once_with(USER)


async def test_a_part_the_hello_omits_is_left_as_it_was(
    session_maker: async_sessionmaker[AsyncSession],
) -> None:
    await _device(session_maker)

    await persist_hello_metadata("d1", USER, None, "android")

    device = await _read(session_maker)
    assert device.platform == "android"
    assert device.capability_status == {"sms_read": "ready"}


async def test_a_hello_with_nothing_to_store_writes_nothing(
    session_maker: async_sessionmaker[AsyncSession], invalidate: AsyncMock
) -> None:
    await _device(session_maker)

    await persist_hello_metadata("d1", USER, None, None)

    invalidate.assert_not_awaited()


async def test_hello_metadata_cannot_be_written_to_another_users_device(
    session_maker: async_sessionmaker[AsyncSession],
) -> None:
    await _device(session_maker)

    await persist_hello_metadata("d1", OTHER_USER, {"sms_read": "ready"}, "android")

    device = await _read(session_maker)
    assert device.platform == "darwin"


@pytest.mark.parametrize(
    "report",
    [
        {"platform": 5},
        {"platform": ""},
        {"platform": "x" * (DEVICE_PLATFORM_MAX_LENGTH + 1)},
        {"capability_status": {"sms_read": True}},
        {"capability_status": ["sms_read"]},
        {
            "capability_status": {
                f"cap{i}": "ready" for i in range(DEVICE_CAPABILITY_STATUS_MAX_ENTRIES + 1)
            }
        },
    ],
    ids=lambda report: str(report)[:40],
)
def test_a_malformed_hello_report_is_rejected(report: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        HelloMetadata.model_validate(report)


def test_a_hello_without_metadata_validates_to_nothing_reported() -> None:
    hello = HelloMetadata.model_validate({"t": "hello", "servers": ["android"]})

    assert (hello.platform, hello.capability_status) == (None, None)
