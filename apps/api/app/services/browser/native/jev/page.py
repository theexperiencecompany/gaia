"""Jev's view of the browser: one atomic snapshot per observation, one guarded input per action.

Runs on the driver's CdpTab, the focused tab of the browser's session. Ported
from browser-use/jev-ultrafast (MIT) jev_ultrafast/browser.py: the snapshot
and its guards run in the page, reachability is hit-tested again just before
input, no input is ever retried, and the read after an input waits on the
page's own facts (DOM and network quiet), not on a timer.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import contextlib
from dataclasses import dataclass
from enum import StrEnum
import hashlib
import json
from pathlib import Path
from typing import Literal, NotRequired, TypedDict, cast, final

from app.constants.browser import (
    JEV_OBSERVE_ATTEMPTS,
    JEV_PARSE_WAIT_SECONDS,
    JEV_SETTLE_MAX_SECONDS,
    JEV_WAIT_SECONDS,
)
from app.services.browser.exceptions import BrowserAutomationError
from app.services.browser.native.driver.cdp import DocumentReplaced, StalePage
from app.services.browser.native.driver.tab import CdpTab, Point, TabInput

_ASSETS = Path(__file__).parent
_SNAPSHOT_JS = (_ASSETS / "snapshot.js").read_text()


@dataclass(frozen=True)
class _PageFunction:
    """One of Jev's scripts: a named function declaration, called inside an IIFE so the page keeps no global."""

    source: str
    name: str

    def call(self, argument: object) -> str:
        return f"(() => {{\n{self.source}\nreturn {self.name}({json.dumps(argument)});\n}})()"


_ACT_JS = (_ASSETS / "act.js").read_text()
_SETTLE_JS = (_ASSETS / "settle.js").read_text()
_ACT = _PageFunction(_ACT_JS, "gaiaJevAct")
_FOCUSED = _PageFunction(_ACT_JS, "gaiaJevFocused")
_VALUE = _PageFunction(_ACT_JS, "gaiaJevValue")
_SET = _PageFunction(_ACT_JS, "gaiaJevSet")
_SETTLE = _PageFunction(_SETTLE_JS, "gaiaJevSettle")
_WAIT = _PageFunction(_SETTLE_JS, "gaiaJevWait")
_GUARD = _PageFunction((_ASSETS / "guard.js").read_text(), "gaiaJevGuard")
#: Inputs whose value is a format the browser parses, not keystrokes: set in the page, then read back.
_SET_IN_PAGE = frozenset({"date", "time", "datetime-local", "month", "week", "range"})
_NOT_SETTLED = "The page did not settle."
_MOVED_ON = "The page changed since this decision."
_NOT_FOCUSED = "The field did not take focus when clicked; nothing was typed."


class JevActionKind(StrEnum):
    """What a snapshot target takes, as snapshot.js names it."""

    CLICK = "click"
    FILL = "fill"
    SECRET = "secret"  # nosec B105 -- an action kind, not a credential
    SELECT = "select"
    SCROLL = "scroll"
    WAIT = "wait"
    ENTER = "enter"


class Covered(StalePage):
    """No press at any of the target's boxes reaches it: hidden, disabled, off-screen or covered."""


class FieldUnfocused(BrowserAutomationError):
    """A field was clicked but did not take focus, so nothing was typed into it."""


class PageLoading(BrowserAutomationError):
    """The document was still parsing (a script it loads had not arrived) when the wait for it ended."""


class FinalStepWithheld(BrowserAutomationError):
    """The action Jev chose is final (a submit, a payment, a consent): it was not taken."""


class Rect(TypedDict):
    x: float
    y: float
    w: float
    h: float


class SelectOption(TypedDict):
    """A choice a dropdown offers that it does not already hold."""

    value: str
    label: str


class PageAction(TypedDict):
    """One executable target from the snapshot; ids are code-owned, never model-written."""

    id: str
    kind: JevActionKind
    label: str
    node: NotRequired[int]
    role: NotRequired[str]
    ident: NotRequired[str]
    #: An <input>'s type attribute, which says what format its value takes.
    input_type: NotRequired[str]
    #: A field's placeholder and pattern attributes: the format the page asks a typed value in.
    placeholder: NotRequired[str]
    pattern: NotRequired[str]
    value: NotRequired[str]
    current_value: NotRequired[str]
    checked: NotRequired[str]
    selected: NotRequired[str]
    expanded: NotRequired[str]
    filled: NotRequired[bool]
    href: NotRequired[str]
    delta: NotRequired[int]
    rect: NotRequired[Rect]
    #: A dropdown's choices; the action that picks one carries its value instead.
    options: NotRequired[list[SelectOption]]
    #: A code typed one character per box: every box, in order; the action's node is the first.
    segments: NotRequired[list[int]]


#: Checks an action and the text it types before it is taken; raises FinalStepWithheld to refuse it.
WithholdFn = Callable[[PageAction, str | None], Awaitable[None]]


class Frame(TypedDict):
    src: str
    same_origin: bool
    #: Whether a same-origin frame's document had finished loading when it was read.
    loaded: bool
    visible: bool


@final
class _Parsing(TypedDict):
    """A document still parsing: it has no body to read yet."""

    loading: Literal[True]
    url: str


@final
class _Snapshot(TypedDict):
    url: str
    title: str
    text: str
    text_cut: bool
    actions: list[PageAction]
    page_key: object
    guards: dict[str, object]
    omitted_actions: int
    frames: list[Frame]
    disabled: list[str]


@dataclass(frozen=True)
class PageState:
    """One atomic observation of the focused tab."""

    url: str
    title: str
    text: str
    #: Whether text was cut at the snapshot's budget, possibly inside a word.
    text_cut: bool
    actions: list[PageAction]
    page_key: object
    guards: dict[str, object]
    frames: list[Frame]
    fingerprint: str
    #: Controls the snapshot found beyond its budget and left out.
    omitted_actions: int = 0
    #: The names of controls the page shows but has disabled: there, not yet usable.
    disabled: tuple[str, ...] = ()


def typed_text(action: PageAction, text: str) -> str:
    """Return what is typed into a field: a one-box-per-character code drops the separators its page draws."""
    segments = action.get("segments")
    if segments is None:
        return text
    characters = "".join(char for char in text if char.isalnum())
    return characters if len(characters) == len(segments) else text


def controls(actions: list[PageAction]) -> list[PageAction]:
    """Return actions as they mean, without where they sit: what changes when the page does."""
    return [cast("PageAction", {k: v for k, v in a.items() if k != "rect"}) for a in actions]


def _fingerprint(snapshot: _Snapshot) -> str:
    """Hash what a person sees change: the document, scroll and fields, the controls and the text.

    A control's position is left out: an animation or a layout shift moves it without changing it.
    """
    content = [snapshot["page_key"], controls(snapshot["actions"]), snapshot["text"]]
    return hashlib.sha256(json.dumps(content).encode()).hexdigest()


def _page_state(snapshot: _Snapshot) -> PageState:
    return PageState(
        url=snapshot["url"],
        title=snapshot["title"],
        text=snapshot["text"],
        text_cut=snapshot["text_cut"],
        actions=snapshot["actions"],
        page_key=snapshot["page_key"],
        guards=snapshot["guards"],
        frames=snapshot["frames"],
        fingerprint=_fingerprint(snapshot),
        omitted_actions=snapshot["omitted_actions"],
        disabled=tuple(snapshot["disabled"]),
    )


class JevPage:
    """The focused tab of the browser, as Jev observes and drives it."""

    def __init__(self, tab: CdpTab, withhold: WithholdFn) -> None:
        self._tab = tab
        #: Raises FinalStepWithheld for an action this run may not take.
        self._withhold = withhold
        #: The last input and the tab it went to, whose effect the next observation waits for.
        self._after_input: tuple[PageAction, TabInput] | None = None

    async def _settle(self, action: PageAction, tab_input: TabInput) -> None:
        """Wait for what the last input set off: its requests done and the DOM quiet for a frame after.

        A document the input replaced is settled in turn, as Chrome holds the call
        until it commits. Capped, since a page that animates or polls is never quiet.
        """
        try:
            async with asyncio.timeout(JEV_SETTLE_MAX_SECONDS):
                await self._until_quiet(action, tab_input)
        except TimeoutError:
            # The cap: the page animates or polls, and is read as it stands.
            return

    async def _until_quiet(self, action: PageAction, tab_input: TabInput) -> None:
        if action["kind"] == JevActionKind.WAIT:
            # A navigation ends the wait as any other change would.
            with contextlib.suppress(DocumentReplaced):
                await self._tab.evaluate(_WAIT.call(JEV_WAIT_SECONDS))
        while True:
            try:
                # True: a quiet frame; False: the page's own cap came first.
                quiet = await self._tab.evaluate(_SETTLE.call(JEV_SETTLE_MAX_SECONDS))
            except DocumentReplaced:
                # A navigation committed: settle the document it brought in turn.
                continue
            if not quiet or not tab_input.requests_pending:
                return
            await tab_input.requests_idle()

    async def observe(self) -> PageState:
        """Read the page once the last input has settled; read again while a navigation replaces it.

        A document still parsing is read again once the tab reports DOMContentLoaded;
        PageLoading when it has not within JEV_PARSE_WAIT_SECONDS.
        """
        if self._after_input is not None:
            (action, tab_input), self._after_input = self._after_input, None
            await self._settle(action, tab_input)
        parse_deadline = asyncio.get_running_loop().time() + JEV_PARSE_WAIT_SECONDS
        for _ in range(JEV_OBSERVE_ATTEMPTS):
            # Set before the read: DOMContentLoaded fired after the read saw "loading" lands here.
            parsed = await self._tab.parsed()
            try:
                snapshot: _Snapshot | _Parsing = cast(
                    "_Snapshot | _Parsing", await self._tab.evaluate(_SNAPSHOT_JS)
                )
            except DocumentReplaced:
                # The next read waits for the new document: Chrome holds it until that commits.
                continue
            if "loading" not in snapshot:
                return _page_state(snapshot)
            try:
                async with asyncio.timeout_at(parse_deadline):
                    await parsed.wait()
            except TimeoutError:
                raise PageLoading(f"The page is still loading: {snapshot['url']}") from None
        raise StalePage(_NOT_SETTLED)

    async def fresh(self, page: PageState, action: PageAction | None = None) -> bool:
        """Whether a decision made on page still holds.

        Every decision checks the page key (document, address, scroll, viewport,
        form state) and an element decision its own target's guard too; visible
        text elsewhere (a clock, a countdown) invalidates neither. Nothing holds
        on a document replaced while it was checked.
        """
        node = action.get("node") if action is not None else None
        try:
            current = await self._tab.evaluate(_GUARD.call(node))
        except DocumentReplaced:
            return False
        return current == [page.page_key, None if node is None else page.guards.get(str(node))]

    async def act(self, action: PageAction, page: PageState, text: str | None = None) -> str | None:
        """Execute one observed action; raises before any input when the page moved on.

        Returns what a field holds once text was put into it, None for every other action.
        """
        await self._withhold(action, text)
        if not await self.fresh(page, action):
            raise StalePage(_MOVED_ON)
        tab_input = await self._tab.input()
        if action["kind"] == JevActionKind.WAIT or (
            action["kind"] == JevActionKind.SCROLL and "node" not in action
        ):
            self._after_input = (action, tab_input)
            if action["kind"] == JevActionKind.SCROLL:
                await tab_input.wheel(action["delta"], None)
            return None
        if text is not None and action.get("input_type") in _SET_IN_PAGE:
            return await self._set(action, tab_input, text)
        target = await self._tab.evaluate(_ACT.call(action))
        if target is None:
            raise Covered
        self._after_input = (action, tab_input)
        return await self._on_target(tab_input, action, cast("Point", target), text)

    async def _set(self, action: PageAction, tab_input: TabInput, text: str) -> str:
        """Set a field whose value is a format in the page; return what it holds after."""
        held = await self._tab.evaluate(_SET.call({"node": action["node"], "text": text}))
        if held is None:
            raise Covered
        self._after_input = (action, tab_input)
        return str(held)

    async def _on_target(
        self, tab_input: TabInput, action: PageAction, point: Point, text: str | None
    ) -> str | None:
        """Send the input a reachable target takes: none for a set dropdown, Enter, the wheel, or a press."""
        kind = action["kind"]
        if kind == JevActionKind.SELECT:
            return None
        if kind == JevActionKind.ENTER:
            await tab_input.enter()
            return None
        if kind == JevActionKind.SCROLL:
            await tab_input.wheel(action["delta"], point)
            return None
        await tab_input.press(point)
        return None if text is None else await self._fill(tab_input, action, text)

    async def _fill(self, tab_input: TabInput, action: PageAction, text: str) -> str | None:
        """Type text into the field the press focused; return what it holds after, None once the page went on."""
        try:
            focused = await self._tab.evaluate(_FOCUSED.call(action["node"]))
        except DocumentReplaced:
            focused = False
        if not focused:
            raise FieldUnfocused(_NOT_FOCUSED)
        await tab_input.type_text(typed_text(action, text))
        try:
            return str(await self._tab.evaluate(_VALUE.call(action)))
        except DocumentReplaced:
            # What was typed submitted the page (a line break pressed Enter): nothing left to read.
            return None

    async def follow_new_tab(self) -> bool:
        """Focus the tab the last click opened, as a person would; True when it opened one."""
        return await self._tab.follow_new_tab()
