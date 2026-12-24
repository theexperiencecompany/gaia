"""GET /api/v1/link-preview is public, allowlisted to named hosts, cached and rate limited."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
from limits.storage import MemoryStorage
from limits.strategies import FixedWindowRateLimiter
import pytest
from tests.helpers import last_await

from app.api.v1.middleware.rate_limiter import limiter
from app.constants.link_preview import LINK_PREVIEW_PER_MINUTE
from app.models.search_models import URLResponse

URL = "/api/v1/link-preview"
REPO = "https://github.com/heygaia/gaia"
INTERNAL = "app.utils.internet_utils"


def _page(url: str, **_policy: object) -> URLResponse:
    return URLResponse(title="heygaia/gaia", website_name="GitHub", url=url)


@pytest.fixture
def scrape() -> Iterator[AsyncMock]:
    """Stub the outbound page fetch, the cache and the stored-page lookup; the real fetcher runs."""
    cache: dict[str, object] = {}
    with (
        patch(f"{INTERNAL}.scrape_url_metadata", new_callable=AsyncMock) as scraped,
        patch(f"{INTERNAL}._validate_url_for_fetch", new_callable=AsyncMock),
        patch(f"{INTERNAL}.get_cache", new=AsyncMock(side_effect=cache.get)),
        patch(
            f"{INTERNAL}.set_cache",
            new=AsyncMock(side_effect=lambda key, value, _ttl: cache.__setitem__(key, value)),
        ),
        patch(f"{INTERNAL}.search_url_repository") as repository,
    ):
        repository.get_by_url = AsyncMock(return_value=None)
        repository.store_if_absent = AsyncMock()
        scraped.side_effect = _page
        yield scraped


async def test_allowed_host_is_previewed_without_a_session(client: AsyncClient, scrape: AsyncMock):
    response = await client.get(URL, params={"url": REPO})

    assert response.status_code == 200
    assert response.json()["title"] == "heygaia/gaia"
    assert last_await(scrape).args == (REPO,)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/page",
        "https://github.com.evil.com/heygaia/gaia",
        "https://evil.com/github.com",
        "https://gist.github.com/x",
        "https://user@github.com/heygaia/gaia",
        "https://github.com:8443/heygaia/gaia",
        "http://github.com/heygaia/gaia",
        "https://github.com./heygaia/gaia",
        "mailto:ada@github.com",
    ],
)
async def test_other_hosts_are_refused_before_any_fetch(
    client: AsyncClient, scrape: AsyncMock, url: str
):
    response = await client.get(URL, params={"url": url})

    assert response.status_code == 400
    assert response.json()["code"] == "link_preview_not_allowed"
    scrape.assert_not_called()


async def test_a_repeat_hover_is_served_from_cache(client: AsyncClient, scrape: AsyncMock):
    first = await client.get(URL, params={"url": REPO})
    second = await client.get(URL, params={"url": REPO})

    assert first.json() == second.json()
    scrape.assert_awaited_once()


@pytest.fixture
def live_limiter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn the route's per-address limit on, counting in memory."""
    storage = MemoryStorage()
    monkeypatch.setattr(limiter, "enabled", True)
    monkeypatch.setattr(limiter, "_storage", storage)
    monkeypatch.setattr(limiter, "_limiter", FixedWindowRateLimiter(storage))


@pytest.mark.usefixtures("live_limiter")
async def test_one_address_is_refused_after_its_minute_allowance(
    client: AsyncClient, scrape: AsyncMock
):
    statuses = [
        (await client.get(URL, params={"url": REPO})).status_code
        for _ in range(LINK_PREVIEW_PER_MINUTE + 1)
    ]

    assert statuses[:-1] == [200] * LINK_PREVIEW_PER_MINUTE
    assert statuses[-1] == 429
