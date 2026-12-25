"""Device refresh-token rotation against real Postgres and Redis: concurrency and a Redis outage.

The row lock of the guarded rotation UPDATE and Redis's own behaviour are what these pin; no fake
can stand in for either.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
from redis.asyncio import Redis

from app.db.redis import redis_cache
from app.db.repositories.bridge_devices import bridge_device_repository
from app.models.device_models import DeviceStatus
from app.services.device import device_service
from app.services.device.device_service import rotate_refresh_token
from app.services.refresh_credential import RetryRecordNotStored, hash_refresh_token
from tests._harness.worker_redis import worker_redis

pytestmark = [pytest.mark.service, pytest.mark.usefixtures("clean_bridge_tables")]

UNREACHABLE_REDIS_URL = "redis://127.0.0.1:1"


@pytest.fixture
async def paired_token(real_redis: Redis, make_user: Callable[[], Awaitable[str]]) -> str:
    user_id = await make_user()
    _, refresh_token = await device_service._create_device(user_id, "Laptop", "macos", "1.0", None)
    return refresh_token


@pytest.fixture
async def redis_down(real_redis: Redis, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Redis]:
    """Point the app's RedisCache at a port nothing listens on; yields the real client to restore."""
    dead = worker_redis(UNREACHABLE_REDIS_URL)
    monkeypatch.setattr(redis_cache, "redis", dead)
    yield real_redis
    await dead.aclose()


async def test_two_concurrent_exchanges_of_one_token_get_one_replacement(paired_token: str) -> None:
    first, second = await asyncio.gather(
        rotate_refresh_token(paired_token), rotate_refresh_token(paired_token)
    )

    assert first == second
    device = await bridge_device_repository.find_by_refresh_hash(hash_refresh_token(first[2]))
    assert device is not None and device.status == DeviceStatus.ACTIVE
    assert device.previous_refresh_token_hash == hash_refresh_token(paired_token)


async def test_concurrent_exchanges_while_redis_is_down_fail_retryably_and_leave_the_device_active(
    paired_token: str, redis_down: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    outcomes = await asyncio.gather(
        rotate_refresh_token(paired_token),
        rotate_refresh_token(paired_token),
        return_exceptions=True,
    )

    assert [type(outcome) for outcome in outcomes] == [RetryRecordNotStored] * 2
    device = await bridge_device_repository.find_by_refresh_hash(hash_refresh_token(paired_token))
    assert device is not None and device.status == DeviceStatus.ACTIVE
    monkeypatch.setattr(redis_cache, "redis", redis_down)
    device_id, _, _ = await rotate_refresh_token(paired_token)
    assert device_id == device.id
