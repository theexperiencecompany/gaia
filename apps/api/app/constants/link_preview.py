"""Hosts the public link-preview route may fetch for signed-out readers, and its limits."""

#: One reason per host: the route fetches a page server-side for anyone, so every host is a decision.
PUBLIC_LINK_PREVIEW_HOSTS: dict[str, str] = {
    "github.com": "GAIA's blog and landing pages link to GitHub repos, which signed-out readers hover.",
}

#: Per address; the metadata is cached, so a reader hovering a page of links stays well inside it.
LINK_PREVIEW_PER_MINUTE = 30
LINK_PREVIEW_PER_HOUR = 200

#: Bounds a slow host: the fetcher's own 10 s read timeout is for signed-in callers.
LINK_PREVIEW_TIMEOUT_SECONDS = 5.0
LINK_PREVIEW_MAX_URL_LENGTH = 2048
