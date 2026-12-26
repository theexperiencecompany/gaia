"""GAIA's own typing of a secret: into the focused field, only when that field is on the secret's site.

The sandbox never holds a secret's value. The API sends it here; the host reads the
focused field itself (through any cross-origin frame) and types only into a password or
one-time-code field whose document is https on the secret's site, so the value can land
neither on another page nor in a field that shows it.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from app.browser_host.cdp_mux import cdp_call
from app.browser_host.focused_page import focused_page
from app.browser_host.host import BrowserHost, HostSession
from app.browser_host.page_inspector import FOCUSED_ELEMENT_SCRIPT, PageInspector
from app.browser_host.sandbox_wire import EVALUATE_METHOD
from app.browser_host.user_only import typed_by_gaia_only
from app.utils.sites import on_site

_TYPING_TIMEOUT_SECONDS = 10.0
_SECURE_SCHEME = "https"
_SELECT_FOCUSED_SCRIPT = f"{FOCUSED_ELEMENT_SCRIPT}.select()"
NOT_A_SECRET_FIELD = "the focused field is not a password or code field"  # nosec B105 -- an error message, not a credential


class FieldNotOnSiteError(RuntimeError):
    """Raised when the focused field is missing or its page is not on the secret's site."""


class FieldNotForSecretError(RuntimeError):
    """Raised when the focused field would show the secret: only a password or one-time-code field takes one."""


async def type_into_focus(host: BrowserHost, session: HostSession, text: str, site: str) -> str:
    """Type text into the focused field when its page is on site; return that page's host."""
    async with focused_page(host, session, timeout=_TYPING_TIMEOUT_SECONDS) as page_session:
        inspector = PageInspector(session.mux)
        try:
            located = await inspector.focused(page_session)
            not_on_site = FieldNotOnSiteError(f"the focused field is not on {site}")
            if located is None:
                raise not_on_site
            page = urlsplit(located.element.document_url)
            if (
                page.scheme != _SECURE_SCHEME
                or page.hostname is None
                or not on_site(page.hostname, site)
            ):
                raise not_on_site
            if typed_by_gaia_only(located.element) is None:
                raise FieldNotForSecretError(NOT_A_SECRET_FIELD)
            # Replace what an earlier try left there: typed after it, a right password is refused.
            await cdp_call(
                session.mux,
                EVALUATE_METHOD,
                {"expression": _SELECT_FOCUSED_SCRIPT},
                session_id=located.cdp_session,
                timeout=_TYPING_TIMEOUT_SECONDS,
            )
            await cdp_call(
                session.mux,
                "Input.insertText",
                {"text": text},
                session_id=page_session,
                timeout=_TYPING_TIMEOUT_SECONDS,
            )
            session.typed_secrets.add(text)
            session.secret_documents.update(
                {
                    await inspector.document(page_session),
                    await inspector.document(located.cdp_session),
                }
            )
            return page.hostname
        finally:
            await inspector.close()
