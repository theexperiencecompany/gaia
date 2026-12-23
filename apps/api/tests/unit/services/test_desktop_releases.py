"""Resolving the newest desktop release, and what the download page is told when GitHub fails.

A failed lookup never errors the request: the last good release keeps serving,
and with none cached the page gets a typed unavailable outcome to fall back on.
"""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from unittest.mock import patch

import fakeredis.aioredis
import httpx
import pytest

from app.constants.cache import DESKTOP_RELEASE_CACHE_KEY
from app.constants.desktop import DESKTOP_RELEASES_PAGE_SIZE, GITHUB_RELEASES_TIMEOUT_SECONDS
from app.db.redis import delete_cache
from app.schemas.desktop_schemas import (
    DesktopReleaseResponse,
    DesktopReleaseUnavailable,
    DesktopReleaseUnavailableReason,
)
from app.services.desktop import releases as releases_module
from app.services.desktop.releases import get_latest_desktop_release

pytestmark = pytest.mark.unit

_RELEASE = {
    "tag_name": "desktop-v1.2.3",
    "name": "Desktop 1.2.3",
    "html_url": "https://github.com/x/releases/desktop-v1.2.3",
    "published_at": "2026-01-02T03:04:05Z",
    "assets": [
        {
            "name": "GAIA.dmg",
            "browser_download_url": "https://example.test/GAIA.dmg",
            "size": 42,
            "content_type": "application/octet-stream",
        }
    ],
}


def _other(tag: str) -> dict[str, object]:
    return {"tag_name": tag, "html_url": f"https://github.com/x/releases/{tag}"}


_RATE_LIMITED = httpx.Response(403, json={"message": "API rate limit exceeded"})

Handler = Callable[[httpx.Request], httpx.Response]


@dataclass
class _Traffic:
    requests: list[httpx.Request] = field(default_factory=list)
    clients: list[dict[str, object]] = field(default_factory=list)


@contextmanager
def _github(handler: Handler) -> Generator[_Traffic]:
    """Drive the real client against a stubbed GitHub; yields every request and client it saw."""
    traffic = _Traffic()
    real_client = httpx.AsyncClient

    def record(request: httpx.Request) -> httpx.Response:
        traffic.requests.append(request)
        return handler(request)

    def build(**kwargs: object) -> httpx.AsyncClient:
        traffic.clients.append(kwargs)
        return real_client(transport=httpx.MockTransport(record), base_url="https://api.github.com")

    with patch.object(httpx, "AsyncClient", build):
        yield traffic


async def test_the_newest_desktop_tag_and_its_assets_are_returned(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    listing = [_other("api-v9"), _RELEASE, _other("desktop-v1.0.0")]
    with _github(lambda request: httpx.Response(200, json=listing)):
        release = await get_latest_desktop_release()

    assert isinstance(release, DesktopReleaseResponse)
    assert release.tag == "desktop-v1.2.3"
    assert [asset.name for asset in release.assets] == ["GAIA.dmg"]


async def test_the_listing_is_asked_for_in_one_page_with_github_headers_and_a_timeout(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    with (
        patch.object(releases_module, "get_github_headers", lambda: {"X-Probe": "headers"}),
        _github(lambda request: httpx.Response(200, json=[_RELEASE])) as traffic,
    ):
        await get_latest_desktop_release()

    (request,) = traffic.requests
    assert request.url.params["per_page"] == str(DESKTOP_RELEASES_PAGE_SIZE)
    assert request.headers["X-Probe"] == "headers"
    assert traffic.clients == [{"timeout": GITHUB_RELEASES_TIMEOUT_SECONDS}]


async def test_a_fresh_lookup_is_served_from_cache_without_calling_github(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    with _github(lambda request: httpx.Response(200, json=[_RELEASE])) as traffic:
        await get_latest_desktop_release()
        release = await get_latest_desktop_release()

    assert isinstance(release, DesktopReleaseResponse)
    assert len(traffic.requests) == 1


async def test_a_rate_limit_after_the_cache_expires_serves_the_last_good_release(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    with _github(lambda request: httpx.Response(200, json=[_RELEASE])):
        await get_latest_desktop_release()
    await delete_cache(DESKTOP_RELEASE_CACHE_KEY)

    with _github(lambda request: _RATE_LIMITED) as traffic:
        release = await get_latest_desktop_release()

    assert len(traffic.requests) == 1
    assert isinstance(release, DesktopReleaseResponse)
    assert release.tag == "desktop-v1.2.3"


async def test_an_unreachable_github_with_nothing_cached_is_unavailable(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    with _github(handler):
        release = await get_latest_desktop_release()

    assert release == DesktopReleaseUnavailable(
        reason=DesktopReleaseUnavailableReason.GITHUB_UNREACHABLE
    )


async def test_a_rate_limit_with_nothing_cached_is_unavailable(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    with _github(lambda request: _RATE_LIMITED):
        release = await get_latest_desktop_release()

    assert release == DesktopReleaseUnavailable(
        reason=DesktopReleaseUnavailableReason.GITHUB_UNREACHABLE
    )


@pytest.mark.parametrize("flag", ["draft", "prerelease"])
async def test_an_unpublished_release_is_not_offered_for_download(
    flag: str, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    with _github(lambda request: httpx.Response(200, json=[{**_RELEASE, flag: True}])):
        release = await get_latest_desktop_release()

    assert release == DesktopReleaseUnavailable(
        reason=DesktopReleaseUnavailableReason.NOT_PUBLISHED
    )


async def test_no_desktop_tag_at_all_is_not_published(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    with _github(lambda request: httpx.Response(200, json=[_other("api")])):
        release = await get_latest_desktop_release()

    assert release == DesktopReleaseUnavailable(
        reason=DesktopReleaseUnavailableReason.NOT_PUBLISHED
    )
