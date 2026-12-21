"""A recap link opens the frames the run really uploaded, each with its caption, on the web app.

Regression: the recap once derived a frame URL for every step from a count, so a step whose
upload failed showed a broken image. Its link was also built on the API's own host, a domain
the user should never be handed.
"""

from __future__ import annotations

import fakeredis.aioredis
import pytest

from app.constants.browser import BROWSER_REPLAY_CODE_TTL_SECONDS
from app.db.redis import redis_cache
from app.schemas.browser import BrowserTaskFrame, ReplayRecord
from app.services.browser import replay as replay_module
from app.services.browser.replay import create_replay_link, resolve_replay_code
from tests.helpers import captured_wide_event

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def link_base(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.services.browser.replay.settings.FRONTEND_URL", "https://heygaia.io")


_FRAMES = [
    BrowserTaskFrame(url="https://cdn/1.jpg", caption="Opened your AWS case"),
    BrowserTaskFrame(url="https://cdn/3.jpg", caption=None),
]


def _code(link: str) -> str:
    return link.rsplit("/recap/", 1)[1]


async def test_a_recap_link_opens_the_screenshots_the_run_uploaded_for_a_week(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    link = await create_replay_link("s1", _FRAMES)

    assert link is not None
    assert link.startswith("https://heygaia.io/recap/")
    assert await resolve_replay_code(_code(link)) == ReplayRecord(session_id="s1", frames=_FRAMES)
    ttl = await fake_redis.ttl(f"browser:replay:{_code(link)}")
    assert BROWSER_REPLAY_CODE_TTL_SECONDS - 10 < ttl <= BROWSER_REPLAY_CODE_TTL_SECONDS
    assert await resolve_replay_code("never-minted") is None


async def test_no_recap_link_when_no_screenshot_uploaded(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    assert await create_replay_link("s1", []) is None
    # Nothing to replay means no code should ever be minted.
    assert await fake_redis.keys() == []


async def test_no_recap_link_when_its_code_was_not_kept_and_the_run_says_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(redis_cache, "redis", None)

    async with captured_wide_event() as event:
        assert await create_replay_link("s1", _FRAMES[:1]) is None

    (error,) = event["errors"]
    assert "replay" in error["msg"]
    assert error["error_type"] == "BrowserUnavailableError"


async def test_minting_reports_the_session_its_frame_count_and_latency_on_the_wide_event(
    fake_redis: fakeredis.aioredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = iter([10.0, 10.75])
    monkeypatch.setattr(replay_module, "perf_counter", lambda: next(clock))

    async with captured_wide_event() as event:
        await create_replay_link("s1", _FRAMES)

    assert event["browser"] == {"session_id": "s1", "replay_shots": 2, "replay_mint_ms": 750}
