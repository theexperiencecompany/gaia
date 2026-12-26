"""Tags the links back to GAIA in an email, so a visit names the email that brought it."""

from html import escape, unescape
import re
from urllib.parse import parse_qsl, urlencode, urlsplit

from app.config.settings import settings
from app.constants.email import EmailKind

_LINK = re.compile(r'(<a\s[^>]*?\bhref=")([^"]+)(")')


def tag_visits(html: str, kind: EmailKind, step: str | None) -> str:
    """Return html with every link to a GAIA page saying which kind of email, and which step of it, it is in."""
    tags = {"utm_source": "gaia", "utm_medium": "email", "utm_campaign": kind.value}
    if step is not None:
        tags["utm_content"] = step
    return _LINK.sub(
        lambda link: f"{link[1]}{escape(_tagged(unescape(link[2]), tags))}{link[3]}", html
    )


def _tagged(url: str, tags: dict[str, str]) -> str:
    """Return url with tags added; one that opens no GAIA page is returned as it is."""
    parts = urlsplit(url)
    # A self-hosted instance serves its API, unsubscribe links included, on the web app's own host.
    if parts.netloc not in _page_hosts() or parts.path.startswith("/api/"):
        return url
    taken = {name for name, _ in parse_qsl(parts.query)}
    added = urlencode({name: value for name, value in tags.items() if name not in taken})
    return parts._replace(query="&".join(filter(None, (parts.query, added)))).geturl()


def _page_hosts() -> set[str]:
    return {urlsplit(base).netloc for base in (settings.FRONTEND_URL, settings.SHORTLINK_BASE_URL)}
