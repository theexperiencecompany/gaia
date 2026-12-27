"""The page as a numbered list, over browser-use's own renderer: what a cell sees after it acts.

browser-use's AxHelpers prints the accessibility tree in page order, one [id] line per control.
Its clicks and waits run page JavaScript the gate holds and answer dialogs by themselves, so only
its rendering is used here: this class waits with reads and never touches the page.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time
from typing import cast

from browser_use.ax import AxHelpers

# Not typing's: the sandbox's Python is 3.11, which has no override.
from typing_extensions import override

#: The longest list one look prints; past it the renderer keeps the top and the last fifth.
LIST_MAX_CHARS = 4000
#: The page has settled once what it holds stays the same this long, and is read as it is at the cap.
_QUIET_SECONDS = 0.15
_SETTLE_CAP_SECONDS = 3.0
_POLL_SECONDS = 0.05
#: A later look lists only what changed when at least this share of its lines was there before.
_SAME_PAGE_SHARE = 0.5
_STATE_READ = (
    "JSON.stringify([location.href, document.title, document.readyState, "
    "document.getElementsByTagName('*').length, "
    "document.body ? document.body.innerText.length : 0])"
)
_CLOSING_LINE = "[/state]"


class PageList(AxHelpers):
    """Lists the attached page, whole on a new page and by what changed on the same one."""

    def __init__(self, cdp: Callable[..., dict[str, object]]) -> None:
        # Not AxHelpers.__init__: it starts a thread that accepts dialogs and drains the event buffer.
        self.cdp = cdp
        self.log = lambda _text: None
        self.last = {}
        self.dialogs = []
        self.nav_errors = {}
        self.acted, self.acted_at = False, 0.0
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(4)
        self._seen: tuple[str, frozenset[str]] = ("", frozenset())

    def _read_state(self) -> list[object]:
        reply = cast(
            "dict[str, dict[str, object]]", self.cdp("Runtime.evaluate", expression=_STATE_READ)
        )
        value = reply["result"].get("value")
        return cast("list[object]", json.loads(value)) if isinstance(value, str) else []

    @override
    def settle(self, cap_ms: float = 0, quiet_ms: float = 0, since: float = 0) -> dict[str, object]:
        """Wait, by reads alone, until the page stops changing; the renderer reads its address off this."""
        del cap_ms, quiet_ms, since
        deadline = time.monotonic() + _SETTLE_CAP_SECONDS
        state: list[object] = []
        still_since = time.monotonic()
        while time.monotonic() < deadline:
            try:
                now = self._read_state()
            except RuntimeError:
                # Between two documents: the next read finds the new one.
                now = []
            if now != state:
                state, still_since = now, time.monotonic()
            elif (
                state and state[2] != "loading" and time.monotonic() - still_since >= _QUIET_SECONDS
            ):
                break
            time.sleep(_POLL_SECONDS)
        if not state:
            return {"why": "cap", "pending": 0}
        return {"why": "quiet", "pending": 0, "probe": {"url": state[0], "title": state[1]}}

    @override
    def _nav_error(self, url: object) -> str | None:
        """browser-use reads this off the event buffer, which stays the harness's own here."""
        del url
        return None

    def look(self, max_chars: int = LIST_MAX_CHARS) -> str:
        """Return the whole page as a numbered list."""
        listed = str(self.state(max=max_chars))
        self._seen = (_address(listed), frozenset(map(_bare, _body(listed))))
        return listed

    def changes(self) -> str:
        """Return the page after an action: whole when it is another page, else only the lines that are new."""
        url, before = self._seen
        listed = self.look()
        body = _body(listed)
        new = [line for line in body if _bare(line) not in before]
        if _address(listed) != url or len(new) > len(body) * (1 - _SAME_PAGE_SHARE):
            return listed
        if not new:
            return "[page] nothing visible changed"
        return "\n".join(
            [
                f"[page] {len(new)} new or changed, the other {len(body) - len(new)} lines as before:",
                *new,
            ]
        )


def _address(listed: str) -> str:
    return listed.split("\n", 1)[0].rsplit(" | ", 1)[-1].split("#", 1)[0]


def _body(listed: str) -> list[str]:
    return [line for line in listed.split("\n")[1:] if line != _CLOSING_LINE]


def _bare(line: str) -> str:
    """A line without its new-id mark, or the focus that moved: neither is a change to the page."""
    return line.removeprefix("*").replace(" focused", "")
