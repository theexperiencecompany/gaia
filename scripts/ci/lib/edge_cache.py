"""Check that Cloudflare answers the live site's pages from its edge cache, behind smoke-web.sh edge-cache.

A page that stops being cached still works, only slower, so nothing else fails:
the site ran for months with every page uncached. Exit 1 on any finding.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import http.client
import sys
import time
from typing import override
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "gaia-edge-cache-check/1.0 (+https://heygaia.io)"
# Every read of every page timing out must still end before the job does (10 minutes).
TIMEOUT_S = 10
# A page's first read after a deploy fills the cache, and the copy takes a moment to land.
ATTEMPTS = 6
WAIT_S = 2.0
STATUS_HEADER = "cf-cache-status"
NO_STATUS = "no cf-cache-status"
# STALE and UPDATING are answered from the edge too, while the app renders a newer copy behind them.
SERVED_FROM_EDGE = frozenset({"HIT", "STALE", "UPDATING", "REVALIDATED"})

# One page per way a page is built: landing, marketing data, blog, translated, the app's own shell, sign-in.
CACHED_PAGES = ("/", "/pricing", "/compare", "/blog", "/fr/compare", "/c", "/todos", "/login")
# Rendered from the visit itself, so a shared copy would be somebody else's. Plain /login reads
# nothing from the visit; with either of these in its query, middleware.ts serves /login/return.
NEVER_CACHED_PAGES = ("/login?return_url=%2Ftodos", "/login?error=1", "/desktop-login")


@dataclass(frozen=True)
class Answer:
    """One read of a page: its HTTP status and what Cloudflare says about the cache."""

    status: int
    cache: str


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Surface a 3xx as its own status, so the page it points at is not checked instead."""

    @override
    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _read(url: str) -> Answer:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310 -- main() checks the scheme
    try:
        with _OPENER.open(request, timeout=TIMEOUT_S) as response:
            response.read()
            return Answer(response.status, response.headers.get(STATUS_HEADER) or NO_STATUS)
    except urllib.error.HTTPError as error:
        return Answer(error.code, error.headers.get(STATUS_HEADER) or NO_STATUS)
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError) as error:
        return Answer(0, f"no answer: {error}")


def _from_edge(answer: Answer) -> bool:
    return answer.status == http.HTTPStatus.OK and answer.cache.upper() in SERVED_FROM_EDGE


def _reads(url: str, wait_s: float) -> list[Answer]:
    """Read a page until the edge answers it, at most ATTEMPTS times."""
    answers = [_read(url)]
    while not _from_edge(answers[-1]) and len(answers) < ATTEMPTS:
        time.sleep(wait_s)
        answers.append(_read(url))
    return answers


def findings(base: str, wait_s: float = WAIT_S) -> list[str]:
    """Return one line per page the edge does not treat as it should."""
    found = []
    for page in CACHED_PAGES:
        answers = _reads(base + page, wait_s)
        seen = ", ".join(f"{a.status} {a.cache}" for a in answers)
        print(f"  {page}: {seen}")
        if not _from_edge(answers[-1]):
            found.append(f"{page} never came from the edge cache in {len(answers)} reads ({seen})")
    for page in NEVER_CACHED_PAGES:
        answers = [_read(base + page) for _ in range(2)]
        seen = ", ".join(f"{a.status} {a.cache}" for a in answers)
        print(f"  {page}: {seen}")
        if any(a.cache.upper() in SERVED_FROM_EDGE for a in answers):
            found.append(
                f"{page} came from the shared cache, and its answer is per visitor ({seen})"
            )
    return found


def main() -> int:
    """Check the site named by --base; exit 1 with one line per finding."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="the deployed site, e.g. https://heygaia.io")
    parser.add_argument("--wait", type=float, default=WAIT_S, help="seconds between two reads")
    options = parser.parse_args()
    if urllib.parse.urlsplit(options.base).scheme not in {"http", "https"}:
        parser.error(f"--base must be an http(s) URL, got {options.base!r}")
    found = findings(options.base.rstrip("/"), options.wait)
    for line in found:
        print(f"::error title=edge cache::{line}", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
