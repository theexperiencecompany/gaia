"""The monthly refusal: GAIA writes it once a window, from facts, and a failed write is alerted, never replaced.

Redis is real (fakeredis), so the cache and its TTL are what production would store.
The writer is the boundary that is stubbed.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import fakeredis.aioredis
import pytest

from app.db.redis import redis_cache
from app.models.notification.notification_models import notification_id
from app.models.tell_models import AllowanceNotice, AllowanceState, WrittenTell
from app.services import monthly_refusal as refusal_module
from app.services.monthly_refusal import monthly_refusal

pytestmark = pytest.mark.unit

USER = "u-refused"
WINDOW = "20990115"
RESET = datetime.now(UTC) + timedelta(days=3)
WRITTEN = WrittenTell(title="Allowance used up", message="This month's allowance is used up.")


@pytest.fixture
async def fake_redis() -> AsyncIterator[fakeredis.aioredis.FakeRedis]:
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with patch.object(redis_cache, "redis", client):
        yield client
    await client.flushall()
    await client.connection_pool.disconnect()


async def test_a_user_who_keeps_sending_costs_one_write_a_window(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    writer = AsyncMock(return_value=WRITTEN)
    with patch.object(refusal_module, "write_tell", writer):
        first = await monthly_refusal(USER, WINDOW, RESET)
        again = await monthly_refusal(USER, WINDOW, RESET)

    assert first == again == WRITTEN.message
    [call] = writer.await_args_list
    assert call.args[0].id == notification_id(USER, "monthly_refusal", WINDOW)
    assert call.args[0].facts == (
        AllowanceNotice(state=AllowanceState.USED_UP, resets_on=f"{RESET:%B} {RESET.day}"),
    )
    ttl = await fake_redis.ttl(f"monthly_refusal:{USER}:{WINDOW}")
    assert timedelta(days=3) - timedelta(minutes=1) < timedelta(seconds=ttl) <= timedelta(days=3)


@pytest.mark.usefixtures("fake_redis")
async def test_a_new_window_is_written_again() -> None:
    writer = AsyncMock(return_value=WRITTEN)
    with patch.object(refusal_module, "write_tell", writer):
        await monthly_refusal(USER, WINDOW, RESET)
        await monthly_refusal(USER, "20990215", RESET)

    assert writer.await_count == 2


@pytest.mark.usefixtures("fake_redis")
async def test_a_failed_write_is_alerted_and_raised_with_no_stand_in() -> None:
    failure = TimeoutError("provider down")
    reported = patch.object(refusal_module, "report_tell_failed")
    with (
        patch.object(refusal_module, "write_tell", AsyncMock(side_effect=failure)),
        reported as report,
        pytest.raises(TimeoutError),
    ):
        await monthly_refusal(USER, WINDOW, RESET)

    [(tell, cause)] = [call.args for call in report.call_args_list]
    assert (tell.user_id, cause) == (USER, failure)
