from collections.abc import Awaitable
import time
from typing import cast

import fakeredis.aioredis
import pytest
from redis.asyncio.client import Pipeline
from redis.exceptions import WatchError

from app.constants.browser import (
    BROWSER_AWAIT_USER_SECONDS,
    BROWSER_CARRIED_APPROVAL_SECONDS,
    BROWSER_CHAT_PREFIX,
    BROWSER_IDLE_SECONDS,
    BROWSER_PAUSED_SECONDS,
    BROWSER_RECORD_PREFIX,
    BROWSER_RELEASE_GRACE_SECONDS,
    BROWSER_USER_PREFIX,
    HandoffDecision,
    HandoffMode,
    IrreversibleKind,
    SensitiveCategory,
)
from app.schemas.browser import BrowserTaskFrame
from app.services.browser.exceptions import BrowserRecordStale
from app.services.browser.names import browser_key
from app.services.browser.registry import (
    SessionRegistryEntry,
    get_handoff_entry,
    get_session_entry,
    handoff_key,
    session_owner,
)
from app.services.browser.store import (
    CarriedApproval,
    FinalStep,
    PendingHandoff,
    StoppedStep,
    chat_browser_keys,
    load_record,
    save_record,
    take_record,
    user_records,
)
from tests.unit.services.browser.conftest import record

_KEY = f"{BROWSER_RECORD_PREFIX}c1"
_HANDOFF = PendingHandoff(
    handoff_id="s1~h",
    category=SensitiveCategory.CREDENTIALS,
    mode=HandoffMode.TAKE_OVER,
    url="https://shop.test/login",
)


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
    window = BROWSER_IDLE_SECONDS + BROWSER_RELEASE_GRACE_SECONDS
    assert window - 5 <= ttl <= window
    assert saved.deadline == pytest.approx(time.time() + BROWSER_IDLE_SECONDS, abs=5)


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
    assert saved.deadline == pytest.approx(time.time() + BROWSER_AWAIT_USER_SECONDS, abs=5)
    assert await fake_redis.ttl(_KEY) > BROWSER_AWAIT_USER_SECONDS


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


def test_settling_with_no_handoff_waiting_is_refused_naming_why() -> None:
    with pytest.raises(ValueError, match=r"^No hand-off waits on the user to settle\.$"):
        record().settle_handoff(HandoffDecision.CONTINUE)


def test_a_browsers_last_use_is_its_deadline_less_its_window() -> None:
    idle = record()
    idle.deadline = 10_000.0
    waiting = record().model_copy(update={"awaiting_user": True, "deadline": 10_000.0})

    assert idle.last_used() == 10_000.0 - BROWSER_IDLE_SECONDS
    assert waiting.last_used() == 10_000.0 - BROWSER_AWAIT_USER_SECONDS


async def test_a_stale_save_names_the_conversation_it_was_refused_for(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    saved = record()
    await save_record("c1", saved)
    await take_record("c1")

    with pytest.raises(BrowserRecordStale) as refused:
        await save_record("c1", saved)

    assert refused.value.conversation_id == "c1"


async def test_a_write_that_races_the_commit_is_stale_for_its_conversation(
    fake_redis: fakeredis.aioredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def raced(self: Pipeline, raise_on_error: bool = True) -> list[object]:
        raise WatchError("a watched key changed")

    monkeypatch.setattr(Pipeline, "execute", raced)

    with pytest.raises(BrowserRecordStale) as refused:
        await save_record("c1", record())

    assert refused.value.conversation_id == "c1"


async def _listed(redis: fakeredis.aioredis.FakeRedis, user_id: str) -> set[str]:
    return await cast("Awaitable[set[str]]", redis.smembers(f"{BROWSER_USER_PREFIX}{user_id}"))


async def test_a_save_lists_the_conversation_under_its_user_for_as_long_as_the_record(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await save_record("c1", record(user_id="u7"))

    assert await _listed(fake_redis, "u7") == {"c1"}
    assert await fake_redis.ttl(f"{BROWSER_USER_PREFIX}u7") == await fake_redis.ttl(_KEY)


async def test_a_waiting_handoff_is_found_by_its_id_until_the_record_goes(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    saved = record("s9", "u7")
    saved.handoff = _HANDOFF
    await save_record("c1", saved)

    assert await get_handoff_entry("s1~h") == SessionRegistryEntry(
        owner="u7", conversation_id="c1", live_ws="ws://host/live/s9", browser="c1"
    )
    assert await fake_redis.ttl(handoff_key("s1~h")) == await fake_redis.ttl(_KEY)

    await take_record("c1")

    assert await get_handoff_entry("s1~h") is None
    assert await _listed(fake_redis, "u7") == set()


async def test_a_users_records_are_their_live_browsers_by_conversation(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await save_record("c1", record("s1", "u1"))
    await save_record("c2", record("s2", "u1"))
    await save_record("c3", record("s3", "u2"))

    mine = await user_records("u1")

    assert {cid: found.host.session_id for cid, found in mine.items()} == {"c1": "s1", "c2": "s2"}


async def test_a_users_records_forget_the_conversation_whose_record_lapsed(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await save_record("c1", record("s1", "u1"))
    await save_record("c2", record("s2", "u1"))
    await fake_redis.delete(f"{BROWSER_RECORD_PREFIX}c2")

    assert list(await user_records("u1")) == ["c1"]
    assert await _listed(fake_redis, "u1") == {"c1"}


async def test_the_session_registry_entry_lives_and_goes_with_the_record(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await save_record("c1", record("s9"))
    assert await get_session_entry("s9") == SessionRegistryEntry(
        owner="u1", conversation_id="c1", live_ws="ws://host/live/s9", browser="c1"
    )
    assert await session_owner("s9") == "u1"
    assert await fake_redis.ttl("browser:sess:s9") == await fake_redis.ttl(_KEY)
    taken = await take_record("c1")
    assert taken is not None and taken.host.session_id == "s9"
    assert await get_session_entry("s9") is None
    assert await take_record("c1") is None


_STEP = FinalStep(final=IrreversibleKind.PAY, summary="Click Pay", site="shop.test")


def test_an_approval_is_carried_only_from_a_session_the_pause_released(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "time", lambda: 1000.0)
    same = record(session_id="s1")
    same.stopped = StoppedStep(refusal_id="r1", session_id="s1", step=_STEP)
    released = record(session_id="s2")
    released.stopped = StoppedStep(refusal_id="r1", session_id="s1", step=_STEP)

    assert not same.carry_approval("r1")
    assert same.carried is None
    assert not released.carry_approval("r2")
    assert released.carry_approval("r1")
    assert released.stopped is None
    assert released.carried == CarriedApproval(
        step=_STEP, until=1000.0 + BROWSER_CARRIED_APPROVAL_SECONDS
    )


def test_a_carried_approval_lapses_at_its_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    carried = CarriedApproval(step=_STEP, until=1000.0)

    monkeypatch.setattr(time, "time", lambda: 999.9)
    assert carried.lets_through(_STEP)
    monkeypatch.setattr(time, "time", lambda: 1000.0)
    assert not carried.lets_through(_STEP)


async def test_a_chats_named_browsers_stay_listed_as_long_as_one_can_be_paused(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await save_record(browser_key("c1", "Tally"), record("s1"))
    await save_record("c1", record("s2"))

    assert await chat_browser_keys("c1") == ["c1", browser_key("c1", "Tally")]
    assert await fake_redis.ttl(f"{BROWSER_CHAT_PREFIX}c1") == BROWSER_PAUSED_SECONDS
