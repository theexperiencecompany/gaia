"""Link previews for signed-out readers, limited to the hosts the public route allows."""

import asyncio
from urllib.parse import urlparse

from app.constants.error_codes import LINK_PREVIEW_NOT_ALLOWED, LINK_PREVIEW_TIMEOUT
from app.constants.link_preview import (
    LINK_PREVIEW_MAX_URL_LENGTH,
    LINK_PREVIEW_TIMEOUT_SECONDS,
    PUBLIC_LINK_PREVIEW_HOSTS,
)
from app.models.search_models import URLResponse
from app.utils.errors import create_error
from app.utils.internet_utils import fetch_url_metadata

HTTPS_PORT = 443


def _is_previewable(url: str) -> bool:
    """Whether url is a plain https link to an allowlisted host: no userinfo, no other port."""
    if len(url) > LINK_PREVIEW_MAX_URL_LENGTH:
        return False
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and parsed.hostname in PUBLIC_LINK_PREVIEW_HOSTS
        and parsed.username is None
        and parsed.password is None
        and port in (None, HTTPS_PORT)
    )


async def public_link_preview(url: str) -> URLResponse:
    """Return the cached or freshly scraped preview of an allowlisted link; refuse any other."""
    if not _is_previewable(url):
        raise create_error(
            "That link cannot be previewed.",
            why="Public previews cover only https links to hosts GAIA has allowlisted.",
            status_code=400,
            code=LINK_PREVIEW_NOT_ALLOWED,
        )
    try:
        async with asyncio.timeout(LINK_PREVIEW_TIMEOUT_SECONDS):
            return await fetch_url_metadata(url, hop_allowed=_is_previewable)
    except TimeoutError as exc:
        raise create_error(
            "The page took too long to answer.",
            status_code=504,
            code=LINK_PREVIEW_TIMEOUT,
        ) from exc
