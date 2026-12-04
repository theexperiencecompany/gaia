"""Turn Browser-Use actions into the caption a user reads.

The one owner of caption text: the step card's goal, which the web card, the
recap and every chat platform show as is, and each action row in the web's tool
thread. Captions come from the actions and the elements they target, never from
the agent's own notes (its next_goal), and never from what was typed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from pydantic import BaseModel, ConfigDict

from app.constants.browser import BrowserHandoffAction, BrowserUseAction
from app.schemas.browser import BrowserAction
from app.utils.sites import host_of

#: Caption for a step that failed before it picked an action to describe.
STEP_ERROR_CAPTION = "That step failed"
#: The most fields or options a caption names before it counts the rest.
_MAX_NAMED = 3
_NEXT_PAGE_LABELS = frozenset({"next", "next page"})


class Tense(Enum):
    """A step is photographed before its actions run (PRESENT); a Jev burst after (PAST)."""

    PRESENT = "present"
    PAST = "past"


@dataclass(frozen=True)
class _Verb:
    """One phrase in both tenses: "Opening" / "Opened"."""

    present: str
    past: str

    def __call__(self, tense: Tense, rest: str = "") -> str:
        verb = {Tense.PRESENT: self.present, Tense.PAST: self.past}[tense]
        return f"{verb} {rest}" if rest else verb


class _Params(BaseModel):
    """The argument fields a caption can name, whatever else the action carried."""

    model_config = ConfigDict(extra="ignore")

    url: str | None = None
    query: str | None = None
    text: str | None = None
    keys: str | None = None
    success: bool = True
    coordinate_x: int | None = None
    coordinate_y: int | None = None


_OPENING = _Verb(present="Opening", past="Opened")
_SEARCHING = _Verb(present="Searching", past="Searched")
_FILLING = _Verb(present="Filling", past="Filled")
_PRESSING = _Verb(present="Pressing", past="Pressed")
_CHOOSING = _Verb(present="Choosing", past="Chose")
_CLICKING = _Verb(present="Clicking", past="Clicked")
_MOVING_ON = _Verb(present="Moving to the next page", past="Moved to the next page")
_CHECKING = _Verb(present="Checking the page", past="Checked the page")
_FINISHED = _Verb(present="Finished", past="Finished")
_STUCK = _Verb(
    present="Could not find a way forward on this page",
    past="Could not find a way forward on this page",
)
_HANDING_OVER = _Verb(present="Handing this step to you", past="Handed this step to you")

#: Actions whose phrase is the same whatever their arguments. Any action not named here
#: or in _RENDERERS (evaluate, write_file, save_as_pdf: the agent's own tooling) is checking.
_FIXED: dict[str, _Verb] = {
    BrowserUseAction.SCROLL: _Verb(present="Scrolling", past="Scrolled"),
    BrowserUseAction.SCROLL_TO_TEXT: _Verb(present="Scrolling", past="Scrolled"),
    BrowserUseAction.GO_BACK: _Verb(present="Going back", past="Went back"),
    BrowserUseAction.WAIT: _Verb(present="Waiting for the page", past="Waited for the page"),
    BrowserUseAction.UPLOAD_FILE: _Verb(present="Uploading a file", past="Uploaded a file"),
    BrowserUseAction.SWITCH: _Verb(present="Switching tabs", past="Switched tabs"),
    BrowserUseAction.CLOSE: _Verb(present="Closing a tab", past="Closed a tab"),
    BrowserHandoffAction.REQUEST_HUMAN_TAKEOVER: _HANDING_OVER,
    BrowserHandoffAction.SOLVE_CAPTCHA_WITH_HELP: _HANDING_OVER,
}


def _shorten(text: str) -> str:
    """Collapse whitespace so multi-line element text reads as one line. Never clips."""
    return " ".join(text.split())


def _names(names: list[str], *, quoted: bool = False) -> str:
    """Join names once each, at most _MAX_NAMED of them: "Name, Email and Role", "A, B, C and 4 more"."""
    unique = list(dict.fromkeys(_shorten(name) for name in names))
    shown = [f'"{name}"' if quoted else name for name in unique[:_MAX_NAMED]]
    hidden = len(unique) - len(shown)
    if hidden:
        return f"{', '.join(shown)} and {hidden} more"
    return shown[0] if len(shown) == 1 else f"{', '.join(shown[:-1])} and {shown[-1]}"


def _counted(count: int, one: str, many: str) -> str:
    return one if count == 1 else f"{count} {many}"


def _opened(group: list[BrowserAction], tense: Tense) -> list[str]:
    hosts = [host_of(_Params.model_validate(a.inputs).url) for a in group]
    named = [host.removeprefix("www.") for host in hosts if host]
    return [_OPENING(tense, _names(named) if named else "the page")]


def _searched(group: list[BrowserAction], tense: Tense) -> list[str]:
    queries = [(p.query or p.text or "").strip() for p in map(_params, group)]
    named = [query for query in queries if query]
    return [_SEARCHING(tense, _names(named, quoted=True) if named else "")]


def _filled(group: list[BrowserAction], tense: Tense) -> list[str]:
    """Name the fields filled, never what went into them: a caption must not show a typed phone number."""
    named = [a.target for a in group if a.target]
    fields = _names(named) if named else _counted(len(group), "a field", "fields")
    return [_FILLING(tense, fields)]


def _pressed(group: list[BrowserAction], tense: Tense) -> list[str]:
    keys = [p.keys for p in map(_params, group) if p.keys]
    return [_PRESSING(tense, _names(keys) if keys else _counted(len(group), "a key", "keys"))]


def _chose(group: list[BrowserAction], tense: Tense) -> list[str]:
    options = [p.text.strip() for p in map(_params, group) if p.text and p.text.strip()]
    if options:
        return [_CHOOSING(tense, _names(options, quoted=True))]
    return [_CHOOSING(tense, _counted(len(group), "an option", "options"))]


def _clicked(group: list[BrowserAction], tense: Tense) -> list[str]:
    phrases: list[str] = []
    named: list[str] = []
    points: list[str] = []
    for action in group:
        params = _params(action)
        if action.target and _shorten(action.target).lower() in _NEXT_PAGE_LABELS:
            phrases = [_MOVING_ON(tense)]
        elif action.target:
            named.append(action.target)
        elif params.coordinate_x is not None and params.coordinate_y is not None:
            # A coordinate click resolves no element, so name the point it hit.
            points.append(f"{params.coordinate_x}, {params.coordinate_y}")
    if named:
        phrases.append(_CLICKING(tense, _names(named, quoted=True)))
    elif points:
        phrases.append(_CLICKING(tense, f"at {_names(points)}"))
    elif not phrases:
        phrases.append(_CLICKING(tense))
    return phrases


def _ended(group: list[BrowserAction], tense: Tense) -> list[str]:
    # The result that follows carries the run's answer; repeating it here put the whole report on a caption.
    gave_up = any(not p.success for p in map(_params, group))
    return [(_STUCK if gave_up else _FINISHED)(tense)]


def _params(action: BrowserAction) -> _Params:
    return _Params.model_validate(action.inputs)


_Renderer = Callable[[list[BrowserAction], Tense], list[str]]
_RENDERERS: dict[str, _Renderer] = {
    BrowserUseAction.NAVIGATE: _opened,
    BrowserUseAction.SEARCH: _searched,
    BrowserUseAction.SEARCH_PAGE: _searched,
    BrowserUseAction.INPUT: _filled,
    BrowserUseAction.SEND_KEYS: _pressed,
    BrowserUseAction.SELECT_DROPDOWN: _chose,
    BrowserUseAction.CLICK: _clicked,
    BrowserUseAction.DONE: _ended,
}


def caption(actions: list[BrowserAction], tense: Tense) -> str:
    """Return one card's caption: each kind of action once, in the order it first ran, joined as one sentence."""
    by_kind: dict[str, list[BrowserAction]] = {}
    for action in actions:
        by_kind.setdefault(action.name, []).append(action)
    phrases: list[str] = []
    for name, group in by_kind.items():
        render = _RENDERERS.get(name)
        phrases.extend(render(group, tense) if render else [_FIXED.get(name, _CHECKING)(tense)])
    unique = list(dict.fromkeys(phrases))
    if not unique:
        return ""
    return ", ".join([unique[0], *(phrase[0].lower() + phrase[1:] for phrase in unique[1:])])
