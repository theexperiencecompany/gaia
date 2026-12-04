"""The page as the executor reads it: title, address, tabs, scroll, and the numbered element list.

The numbers are Browser-Use's selector map (driver.PageRead.elements), so an
action by number resolves the way its own agent's would. The whole snapshot sits
between SNAPSHOT_MARKER tags: the executor's context keeps only the newest one
(agents/middleware/browser_snapshots.py).
"""

from __future__ import annotations

from collections.abc import Iterable

from app.constants.browser import (
    BROWSER_ELEMENTS_MAX_CHARS,
    BROWSER_FIELD_VALUE_CHARS,
    BROWSER_MAX_FIELD_VALUES,
    BROWSER_MAX_TABS,
    SNAPSHOT_END_MARKER,
    SNAPSHOT_MARKER,
)
from app.services.browser.driver.page import PASSWORD_SET, PageRead
from app.services.browser.live import LiveBrowser
from app.services.browser.secrets import RunSecrets

_TAB_TITLE_CHARS = 40
_ESCAPED_END = SNAPSHOT_END_MARKER.replace("<", "&lt;")


def _scroll_line(page: PageRead) -> str | None:
    if page.screens_above is None or page.screens_below is None:
        return None
    return f"Scroll: {page.screens_above:.1f} screens above, {page.screens_below:.1f} below"


def _tabs_line(page: PageRead) -> str | None:
    if len(page.tabs) < 2:
        return None
    tabs = [
        f"{tab.tab_id} {tab.title[:_TAB_TITLE_CHARS] or tab.url}"
        + (" (current)" if tab.url == page.url else "")
        for tab in page.tabs[:BROWSER_MAX_TABS]
    ]
    return "Tabs: " + "; ".join(tabs)


def _values_line(page: PageRead, secrets: RunSecrets, secret_names: Iterable[str]) -> list[str]:
    """Return what the page's fields hold, every value withheld when a secret in them could not be masked."""
    if not page.field_values:
        return []
    blind = secrets.lacks_any(secret_names)
    shown = page.field_values[:BROWSER_MAX_FIELD_VALUES]
    filled = "; ".join(
        f"{field.label} = {_field_value(field.value, secrets, blind)}" for field in shown
    )
    left = len(page.field_values) - len(shown)
    return [f"Filled now: {filled}" + (f" (and {left} more fields)" if left else "")]


def _field_value(value: str, secrets: RunSecrets, blind: bool) -> str:
    if blind and value:
        return PASSWORD_SET
    return secrets.excerpt(
        value[:BROWSER_FIELD_VALUE_CHARS], len(value) > BROWSER_FIELD_VALUE_CHARS
    )


def _elements(page: PageRead) -> str:
    """Return the element list within its budget, cut at a whole line and saying how much was cut."""
    if len(page.elements) <= BROWSER_ELEMENTS_MAX_CHARS:
        return page.elements
    kept = page.elements[:BROWSER_ELEMENTS_MAX_CHARS].rsplit("\n", 1)[0]
    cut = page.elements.count("\n") - kept.count("\n")
    return f"{kept}\n[{cut} more lines of elements not shown: scroll or read the page]"


def render_snapshot(page: PageRead, secrets: RunSecrets, secret_names: Iterable[str]) -> str:
    """Return the page between snapshot tags, secrets masked; secret_names are every secret the run was given."""
    elements = _elements(page)
    lines = [
        f"Title: {page.title}",
        f"URL: {page.url}",
        *(line for line in (_tabs_line(page), _scroll_line(page)) if line),
        *(f"Dialog closed: {message}" for message in page.dialogs),
        *_values_line(page, secrets, secret_names),
        "Elements ([n] is the number to act on; indented lines belong to the element above):",
        elements or "(no interactive elements: the page may still be loading)",
    ]
    # The page's own text never closes the tag: it stays data, and the trim stubs it whole.
    body = "\n".join(lines).replace(SNAPSHOT_END_MARKER, _ESCAPED_END)
    return secrets.mask(f"{SNAPSHOT_MARKER}\n{body}\n{SNAPSHOT_END_MARKER}")


async def take_snapshot(browser: LiveBrowser) -> str:
    """Read the page now and return it as the executor reads it; element numbers refer to this read."""
    page = await browser.driver.read()
    browser.snapshotted = True
    return render_snapshot(page, browser.secrets, browser.record.secret_names)
