"""public_link_preview refuses every host but the allowlisted ones and bounds a slow page."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.error_codes import LINK_PREVIEW_NOT_ALLOWED, LINK_PREVIEW_TIMEOUT
from app.constants.link_preview import (
    LINK_PREVIEW_MAX_URL_LENGTH,
    LINK_PREVIEW_TIMEOUT_SECONDS,
)
from app.models.search_models import URLResponse
from app.services.link_preview_service import public_link_preview
from app.utils.errors import AppError

FETCH = "app.services.link_preview_service.fetch_url_metadata"
REPO = "https://github.com/heygaia/gaia"


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/page",
        "https://github.com.evil.com/heygaia/gaia",
        "https://gist.github.com/x",
        "https://user@github.com/heygaia/gaia",
        "https://user:secret@github.com/heygaia/gaia",
        "https://github.com:8443/heygaia/gaia",
        "https://github.com:notaport/heygaia/gaia",
        "http://github.com/heygaia/gaia",
        "https://github.com./heygaia/gaia",
        f"{REPO}/{'a' * LINK_PREVIEW_MAX_URL_LENGTH}",
    ],
)
async def test_refuses_a_link_off_the_allowlist_without_fetching(url: str):
    with patch(FETCH, new_callable=AsyncMock) as fetch:
        with pytest.raises(AppError) as refused:
            await public_link_preview(url)

    assert refused.value.message == "That link cannot be previewed."
    assert (
        refused.value.why == "Public previews cover only https links to hosts GAIA has allowlisted."
    )
    assert refused.value.status_code == 400
    assert refused.value.code == LINK_PREVIEW_NOT_ALLOWED
    fetch.assert_not_called()


AT_LENGTH_LIMIT = REPO + "/" + "a" * (LINK_PREVIEW_MAX_URL_LENGTH - len(REPO) - 1)


@pytest.mark.parametrize("url", [REPO, "https://github.com:443/heygaia/gaia", AT_LENGTH_LIMIT])
async def test_returns_the_fetched_preview_of_an_allowlisted_link(url: str):
    page = URLResponse(title="heygaia/gaia", url=url)
    with patch(FETCH, new_callable=AsyncMock, return_value=page) as fetch:
        assert await public_link_preview(url) == page

    fetch.assert_awaited_once_with(url)


async def test_a_page_slower_than_the_timeout_is_a_504(monkeypatch: pytest.MonkeyPatch):
    async def slow_page(_url: str) -> URLResponse:
        await asyncio.sleep(LINK_PREVIEW_TIMEOUT_SECONDS)
        return URLResponse(url=REPO)

    monkeypatch.setattr("app.services.link_preview_service.LINK_PREVIEW_TIMEOUT_SECONDS", 0.01)
    with patch(FETCH, new=slow_page):
        with pytest.raises(AppError) as timed_out:
            await public_link_preview(REPO)

    assert timed_out.value.message == "The page took too long to answer."
    assert timed_out.value.status_code == 504
    assert timed_out.value.code == LINK_PREVIEW_TIMEOUT
