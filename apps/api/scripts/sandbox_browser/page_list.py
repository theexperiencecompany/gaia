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
from typing import NamedTuple, cast

from browser_use.ax import AxHelpers

# Not typing's: the sandbox's Python is 3.11, which has no override.
from typing_extensions import override

#: The longest list one look prints; past it the renderer keeps the top and the last fifth.
LIST_MAX_CHARS = 4000
#: A page has settled once its words stay the same this long, and is read as it is at the cap.
_QUIET_SECONDS = 0.15
_SETTLE_CAP_SECONDS = 3.0
#: A page just opened draws in bursts: it takes longer to count as still, and may take longer to.
_OPENING_QUIET_SECONDS = 0.5
_OPENING_CAP_SECONDS = 7.0
#: An opened page with no words and no control yet is only its shell, however still, until this long.
_SHELL_CAP_SECONDS = 5.0
#: Words that change by less than this share are a clock or a carousel, not a page still drawing.
_SAME_WORDS_SHARE = 0.02
_POLL_SECONDS = 0.1
#: A later look lists only what changed when at least this share of its lines was there before.
_SAME_PAGE_SHARE = 0.5
_STATE_READ = (
    "JSON.stringify([location.href, document.title, document.readyState, "
    "document.body ? document.body.innerText.trim().length : 0, "
    "document.querySelectorAll('a,button,input,select,textarea').length])"
)
_CLOSING_LINE = "[/state]"


class _PageState(NamedTuple):
    """Where the page is, and how much it says."""

    url: str
    title: str
    ready: str
    chars: int
    controls: int

    @property
    def drawn(self) -> bool:
        return self.ready != "loading"

    @property
    def is_shell(self) -> bool:
        """Whether the page holds nothing yet: its script still has to draw it."""
        return not self.chars and not self.controls and self.url.startswith("http")

    def says_the_same_as(self, before: _PageState) -> bool:
        return (
            self.url == before.url
            and abs(self.chars - before.chars) <= before.chars * _SAME_WORDS_SHARE
        )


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

    def _read_state(self) -> _PageState | None:
        """Read where the page is and how much it says; None between two documents."""
        try:
            reply = cast(
                "dict[str, dict[str, object]]",
                self.cdp("Runtime.evaluate", expression=_STATE_READ),
            )
        except RuntimeError:
            return None
        value = reply["result"].get("value")
        return _PageState(*json.loads(value)) if isinstance(value, str) else None

    @override
    def settle(self, cap_ms: float = 0, quiet_ms: float = 0, since: float = 0) -> dict[str, object]:
        """Wait, by reads alone, until the page stops changing; the renderer reads its address off this."""
        del cap_ms, quiet_ms, since
        started = still_since = time.monotonic()
        state: _PageState | None = None
        while True:
            now, at = self._read_state(), time.monotonic()
            opening = now is not None and _bare_url(now.url) != self._seen[0]
            if now is None or state is None or not now.says_the_same_as(state):
                state, still_since = now, at
            quiet = _OPENING_QUIET_SECONDS if opening else _QUIET_SECONDS
            waited = at - started
            shell = opening and now is not None and now.is_shell and waited < _SHELL_CAP_SECONDS
            # What it says may have come while it was loading: only now tells whether it still is.
            if now is not None and now.drawn and not shell and at - still_since >= quiet:
                break
            if waited >= (_OPENING_CAP_SECONDS if opening or now is None else _SETTLE_CAP_SECONDS):
                break
            time.sleep(_POLL_SECONDS)
        if state is None:
            return {"why": "cap", "pending": 0}
        return {"why": "quiet", "pending": 0, "probe": {"url": state.url, "title": state.title}}

    @override
    def _nav_error(self, url: object) -> str | None:
        """browser-use reads this off the event buffer, which stays the harness's own here."""
        del url
        return None

    def await_opened(self) -> None:
        """Wait until the page just opened shows what it holds, at the address it was already on too."""
        self._seen = ("", frozenset())
        probe = cast("dict[str, str]", self.settle().get("probe", {}))
        self._seen = (_bare_url(probe.get("url", "")), frozenset())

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


def _bare_url(url: str) -> str:
    return url.split("#", 1)[0]


def _address(listed: str) -> str:
    return _bare_url(listed.split("\n", 1)[0].rsplit(" | ", 1)[-1])


def _body(listed: str) -> list[str]:
    return [line for line in listed.split("\n")[1:] if line != _CLOSING_LINE]


def _bare(line: str) -> str:
    """A line without its new-id mark, or the focus that moved: neither is a change to the page."""
    return line.removeprefix("*").replace(" focused", "")
