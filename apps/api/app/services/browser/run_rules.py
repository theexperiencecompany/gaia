"""A run's own rules about the sites it opens and its time: deterministic and pure.

A URL the user wrote is opened as they wrote it; their site failing its open and
its retry ends the run; and a run is told its time is nearly up, then stops at its cap.
run_stop.py acts on the endings, browser_tools.py says the warning.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from app.browser_host.user_only import BROWSER_ERROR_SCHEMES
from app.browser_host.wire import PageLoad
from app.config.settings import settings
from app.constants.browser import (
    BROWSER_RUN_WARN_SHARE,
    NEARLY_OUT_OF_TIME,
    SECURITY_WARNING_UNNAMED,
    SERVER_ERROR_STATUS,
    SITE_REFUSED,
    SITE_REFUSED_STATUSES,
)

#: A web address as a user writes one in a message, up to the space or bracket after it.
_WRITTEN_URL = re.compile(r"https?://[^\s<>\"'()\[\]]+", re.IGNORECASE)
#: What may follow a URL in a sentence without being part of it.
_SENTENCE_END = ".,;:!?"
#: A URL's scheme, which a model may change (http for https) when it repeats the URL.
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)
_WWW = "www."
SECONDS_PER_MINUTE = 60


def unreachable(load: PageLoad) -> str | None:
    """Return why a page just opened was not reached (the browser's error code, the server's 5xx); None when it loaded."""
    if urlsplit(load.url).scheme in BROWSER_ERROR_SCHEMES:
        return load.error_code or SECURITY_WARNING_UNNAMED
    if load.status >= SERVER_ERROR_STATUS:
        return f"HTTP {load.status}"
    return None


def refused(load: PageLoad) -> str | None:
    """Say how a site turned the page's request away; None when it served it."""
    if load.status not in SITE_REFUSED_STATUSES:
        return None
    return SITE_REFUSED.format(host=urlsplit(load.url).hostname, status=load.status)


def _bare(url: str) -> str:
    # pragma: no mutate start — a bare URL is only ever compared with another, in the same case
    return _SCHEME.sub("", url.strip()).rstrip("/").lower()
    # pragma: no mutate end


def as_written(url: str, said_by_user: tuple[str, ...]) -> str:
    """Return the URL the user wrote that url repeats apart from its scheme, a trailing slash or letter case; else url."""
    wanted = _bare(url)
    written = (
        found.group(0).rstrip(_SENTENCE_END)
        for words in said_by_user
        for found in _WRITTEN_URL.finditer(words)
    )
    return next((theirs for theirs in written if _bare(theirs) == wanted), url)


def users_site(url: str, said_by_user: tuple[str, ...]) -> bool:
    """Whether the URL's site is one the user named in their own words."""
    host = urlsplit(url).hostname
    if not host:
        return False
    site = host.removeprefix(_WWW)
    return any(site in words.lower() for words in said_by_user)


def out_of_time(started_at: float, now: float) -> bool:
    """Whether a run that first drove the browser at started_at has used its time cap by now."""
    return now - started_at >= settings.BROWSER_RUN_CAP_SECONDS


def time_warning(started_at: float, now: float) -> str | None:
    """Return what tells the executor its run is near its time cap; None before that, and once past it, when the stop says so."""
    spent, cap = now - started_at, settings.BROWSER_RUN_CAP_SECONDS
    if not cap * BROWSER_RUN_WARN_SHARE <= spent < cap:
        return None
    return NEARLY_OUT_OF_TIME.format(
        spent=round(spent / SECONDS_PER_MINUTE), left=round((cap - spent) / SECONDS_PER_MINUTE)
    )
