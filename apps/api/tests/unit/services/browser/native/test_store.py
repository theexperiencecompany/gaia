import time

import fakeredis.aioredis
import pytest

from app.constants.browser import HandoffMode, SensitiveCategory
from app.constants.browser_native import (
    BROWSER_NATIVE_AWAIT_USER_SECONDS,
    BROWSER_NATIVE_IDLE_SECONDS,
    BROWSER_NATIVE_RECORD_PREFIX,
    BROWSER_NATIVE_RELEASE_GRACE_SECONDS,
)
from app.schemas.browser import BrowserTaskFrame
from app.services.browser.exceptions import BrowserRecordStale
from app.services.browser.native.store import (
    PendingHandoff,
    load_record,
    save_record,
    take_record,
)
from app.services.browser.registry import SessionRegistryEntry, get_session_entry, session_owner
from tests.unit.services.browser.native.conftest import record

_KEY = f"{BROWSER_NATIVE_RECORD_PREFIX}c1"


async def test_a_saved_record_loads_back_as_the_next_generation(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    saved = record("s9").model_copy(
        update={"steps": 3, "frames": [BrowserTaskFrame(url="a.jpg", caption="Opened")]}
    )
    await save_record("c1", saved)
    assert saved.generation == 1
    assert await load_record("c1") == saved
    assert await load_record("c2") is None


async def test_a_save_restarts_the_idle_window_and_outlives_it_by_the_grace(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    saved = record()
    await save_record("c1", saved)
    ttl = await fake_redis.ttl(_KEY)
    window = BROWSER_NATIVE_IDLE_SECONDS + BROWSER_NATIVE_RELEASE_GRACE_SECONDS
    assert window - 5 <= ttl <= window
    assert saved.deadline == pytest.approx(time.time() + BROWSER_NATIVE_IDLE_SECONDS, abs=5)


@pytest.mark.parametrize(
    "waiting",
    [
        {"awaiting_user": True},
        {
            "handoff": PendingHandoff(
                handoff_id="s1~h",
                category=SensitiveCategory.CREDENTIALS,
                mode=HandoffMode.TAKE_OVER,
                url="https://shop.test/login",
            )
        },
    ],
)
async def test_a_browser_waiting_on_the_user_lives_as_long_as_their_answer_may_take(
    fake_redis: fakeredis.aioredis.FakeRedis, waiting: dict[str, object]
) -> None:
    """S4: a browser waiting on an approval or an ask was released after the 15-minute idle window."""
    saved = record().model_copy(update=waiting)
    await save_record("c1", saved)
    assert saved.deadline == pytest.approx(time.time() + BROWSER_NATIVE_AWAIT_USER_SECONDS, abs=5)
    assert await fake_redis.ttl(_KEY) > BROWSER_NATIVE_AWAIT_USER_SECONDS


async def test_a_save_from_an_older_generation_is_refused_and_leaves_the_newer_record(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    """S6: a process's stale copy overwrote another process's step count and photos."""
    newer = record()
    await save_record("c1", newer)
    stale = newer.model_copy(deep=True)
    newer.steps, newer.frames = 4, [BrowserTaskFrame(url="4.jpg")]
    await save_record("c1", newer)
    stale.steps = 1
    with pytest.raises(BrowserRecordStale):
        await save_record("c1", stale)
    stored = await load_record("c1")
    assert stored is not None
    assert (stored.generation, stored.steps, stored.frames) == (
        2,
        4,
        [BrowserTaskFrame(url="4.jpg")],
    )


async def test_a_save_after_the_browser_was_released_is_refused(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    saved = record()
    await save_record("c1", saved)
    await take_record("c1")
    with pytest.raises(BrowserRecordStale):
        await save_record("c1", saved)
    assert await load_record("c1") is None


async def test_the_session_registry_entry_lives_and_goes_with_the_record(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await save_record("c1", record("s9"))
    assert await get_session_entry("s9") == SessionRegistryEntry(
        owner="u1", conversation_id="c1", live_ws="ws://host/live/s9"
    )
    assert await session_owner("s9") == "u1"
    assert await fake_redis.ttl("browser:sess:s9") == await fake_redis.ttl(_KEY)
    taken = await take_record("c1")
    assert taken is not None and taken.host.session_id == "s9"
    assert await get_session_entry("s9") is None
    assert await take_record("c1") is None
