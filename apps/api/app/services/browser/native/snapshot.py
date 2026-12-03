"""The page as the executor reads it: title, address, tabs, scroll, and the numbered element list.

The numbers are Browser-Use's selector map (driver.PageRead.elements), so an
action by number resolves the way its own agent's would. The whole snapshot sits
between SNAPSHOT_MARKER tags: the executor's context keeps only the newest one
(agents/middleware/browser_snapshots.py).
"""

from __future__ import annotations

from app.constants.browser_native import (
    BROWSER_NATIVE_ELEMENTS_MAX_CHARS,
    BROWSER_NATIVE_MAX_TABS,
    SNAPSHOT_END_MARKER,
    SNAPSHOT_MARKER,
)
from app.services.browser.jev.secrets import RunSecrets
from app.services.browser.native.driver import PageRead
from app.services.browser.native.live import NativeBrowser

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
        for tab in page.tabs[:BROWSER_NATIVE_MAX_TABS]
    ]
    return "Tabs: " + "; ".join(tabs)


def _values_line(page: PageRead) -> list[str]:
    if not page.field_values:
        return []
    filled = "; ".join(f"{field.label} = {field.value}" for field in page.field_values)
    return [f"Filled now: {filled}"]


def render_snapshot(page: PageRead, secrets: RunSecrets) -> str:
    """Return the page between snapshot tags, secrets masked."""
    elements = page.elements
    if len(elements) > BROWSER_NATIVE_ELEMENTS_MAX_CHARS:
        elements = elements[:BROWSER_NATIVE_ELEMENTS_MAX_CHARS] + "\n[more elements below: scroll]"
    lines = [
        f"Title: {page.title}",
        f"URL: {page.url}",
        *(line for line in (_tabs_line(page), _scroll_line(page)) if line),
        *(f"Dialog closed: {message}" for message in page.dialogs),
        *_values_line(page),
        "Elements ([n] is the number to act on; indented lines belong to the element above):",
        elements or "(no interactive elements: the page may still be loading)",
    ]
    # The page's own text never closes the tag: it stays data, and the trim stubs it whole.
    body = "\n".join(lines).replace(SNAPSHOT_END_MARKER, _ESCAPED_END)
    return secrets.mask(f"{SNAPSHOT_MARKER}\n{body}\n{SNAPSHOT_END_MARKER}")


async def take_snapshot(browser: NativeBrowser) -> str:
    """Read the page now and return it as the executor reads it; element numbers refer to this read."""
    page = await browser.driver.read()
    browser.snapshotted = True
    return render_snapshot(page, browser.secrets)
