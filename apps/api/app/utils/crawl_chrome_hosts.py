"""Remember the sites Obscura cannot read, so the next crawl starts them on Chrome."""

from urllib.parse import urlsplit

from app.constants.cache import CRAWL_NEEDS_CHROME_PREFIX, CRAWL_NEEDS_CHROME_TTL
from app.db.redis import redis_cache


def _key(url: str) -> str:
    return f"{CRAWL_NEEDS_CHROME_PREFIX}{(urlsplit(url).hostname or '').lower()}"


async def needs_chrome(url: str) -> bool:
    """Whether Chrome recently read this URL's site when Obscura could not."""
    return await redis_cache.get(_key(url)) is True


async def remember_needs_chrome(url: str) -> None:
    """Start this URL's site on Chrome until the entry expires and Obscura is tried again."""
    await redis_cache.set(_key(url), True, CRAWL_NEEDS_CHROME_TTL)
