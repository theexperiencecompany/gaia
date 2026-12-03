import fakeredis.aioredis
import pytest

from app.constants.browser_native import BROWSER_NATIVE_IDLE_SECONDS, BROWSER_NATIVE_RECORD_PREFIX
from app.db.redis import redis_cache
from app.services.browser.exceptions import BrowserUnavailableError
from app.services.browser.native.store import delete_record, load_record, save_record
from tests.unit.services.browser.native.conftest import record


async def test_a_saved_record_loads_back_under_its_conversation(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    saved = record("s9").model_copy(update={"steps": 3, "shots": ["a.jpg", "b.jpg"]})
    await save_record("c1", saved)
    assert await load_record("c1") == saved
    assert await load_record("c2") is None


async def test_a_save_restarts_the_idle_window(fake_redis: fakeredis.aioredis.FakeRedis) -> None:
    await save_record("c1", record())
    ttl = await fake_redis.ttl(f"{BROWSER_NATIVE_RECORD_PREFIX}c1")
    assert BROWSER_NATIVE_IDLE_SECONDS - 5 <= ttl <= BROWSER_NATIVE_IDLE_SECONDS


async def test_a_deleted_record_is_gone(fake_redis: fakeredis.aioredis.FakeRedis) -> None:
    await save_record("c1", record())
    await delete_record("c1")
    assert await load_record("c1") is None


async def test_a_save_redis_refuses_raises_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redis_cache, "redis", None)
    with pytest.raises(BrowserUnavailableError, match="storage unavailable"):
        await save_record("c1", record())
