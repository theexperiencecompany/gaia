"""Resolve the latest published GAIA desktop release from GitHub Releases.

Every app in the monorepo publishes into one GitHub Releases feed, so the newest
desktop-* tag is usually buried several entries below the most recent web/api
releases. The web download page calls this so its buttons can link straight to
the right platform binary instead of dumping users on the raw GitHub releases list.
"""

import httpx
from pydantic import BaseModel, TypeAdapter

from app.agents.skills.utils import GITHUB_API_BASE, get_github_headers
from app.constants.cache import (
    DESKTOP_RELEASE_CACHE_KEY,
    DESKTOP_RELEASE_CACHE_TTL,
    DESKTOP_RELEASE_STALE_KEY,
)
from app.constants.desktop import (
    DESKTOP_RELEASE_TAG_PREFIX,
    DESKTOP_RELEASES_PAGE_SIZE,
    GAIA_GITHUB_REPO,
    GITHUB_RELEASES_TIMEOUT_SECONDS,
)
from app.decorators.caching import Cacheable, ServeStale
from app.schemas.desktop_schemas import (
    DesktopReleaseAsset,
    DesktopReleaseResponse,
    DesktopReleaseUnavailable,
    DesktopReleaseUnavailableReason,
    LatestDesktopRelease,
)
from shared.py.wide_events import log


class _GitHubAsset(BaseModel):
    """One downloadable file attached to a GitHub release."""

    name: str
    browser_download_url: str
    size: int = 0
    content_type: str | None = None


class _GitHubRelease(BaseModel):
    """The fields of a GitHub release this page reads."""

    tag_name: str
    html_url: str
    name: str | None = None
    published_at: str | None = None
    draft: bool = False
    prerelease: bool = False
    assets: list[_GitHubAsset] = []


_RELEASE_LIST = TypeAdapter(list[_GitHubRelease])


class DesktopReleaseNotPublishedError(Exception):
    """GitHub answered, and its recent releases hold no published desktop-* tag."""


async def get_latest_desktop_release() -> LatestDesktopRelease:
    """Return the newest desktop release, or why none can be offered.

    A GitHub failure (a rate limit, an outage) serves the last release GitHub
    returned; with none stored it is the unavailable outcome, never an error.
    """
    try:
        return await _published_desktop_release()
    except httpx.HTTPError as exc:
        log.warning(
            "GitHub releases lookup failed with no stored release to serve",
            error_type=type(exc).__name__,
            error=str(exc),
        )
        return DesktopReleaseUnavailable(reason=DesktopReleaseUnavailableReason.GITHUB_UNREACHABLE)
    except DesktopReleaseNotPublishedError:
        return DesktopReleaseUnavailable(reason=DesktopReleaseUnavailableReason.NOT_PUBLISHED)


@Cacheable(
    key_pattern=DESKTOP_RELEASE_CACHE_KEY,
    ttl=DESKTOP_RELEASE_CACHE_TTL,
    model=DesktopReleaseResponse,
)
@ServeStale(key=DESKTOP_RELEASE_STALE_KEY, errors=(httpx.HTTPError,), model=DesktopReleaseResponse)
async def _published_desktop_release() -> DesktopReleaseResponse:
    """Return the newest non-draft, non-prerelease desktop-* release and its assets."""
    async with httpx.AsyncClient(timeout=GITHUB_RELEASES_TIMEOUT_SECONDS) as client:
        response = await client.get(
            f"{GITHUB_API_BASE}/repos/{GAIA_GITHUB_REPO}/releases",
            params={"per_page": DESKTOP_RELEASES_PAGE_SIZE},
            headers=get_github_headers(),
        )
        response.raise_for_status()
        releases = _RELEASE_LIST.validate_python(response.json())

    latest = next(
        (
            release
            for release in releases
            if release.tag_name.startswith(DESKTOP_RELEASE_TAG_PREFIX)
            and not release.draft
            and not release.prerelease
        ),
        None,
    )
    if latest is None:
        raise DesktopReleaseNotPublishedError

    assets = [
        DesktopReleaseAsset(
            name=asset.name,
            download_url=asset.browser_download_url,
            size=asset.size,
            content_type=asset.content_type,
        )
        for asset in latest.assets
    ]
    log.set(desktop_release={"tag": latest.tag_name, "asset_count": len(assets)})
    return DesktopReleaseResponse(
        tag=latest.tag_name,
        name=latest.name,
        html_url=latest.html_url,
        published_at=latest.published_at,
        assets=assets,
    )
