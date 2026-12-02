"""Turn a Browser-Use action into a human-readable caption.

The one owner of caption text: the step card's goal, which the web card, the
recap and every chat platform show as is. Captions are built from the actions and
the elements they target, never from the agent's own notes (its next_goal).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

from pydantic import BaseModel, ConfigDict

from app.constants.browser import BROWSER_USE_INPUT_ACTION, BrowserHandoffAction
from app.schemas.browser import BrowserAction
from app.utils.sites import host_of


def _shorten(text: str) -> str:
    """Collapse whitespace so multi-line element text reads as one line. Never clips."""
    return " ".join(text.split())


class _ActionParams(BaseModel):
    """The argument fields a caption can name, whatever else the action carried."""

    model_config = ConfigDict(extra="ignore")

    url: str | None = None
    query: str | None = None
    text: str | None = None
    success: bool = True
    coordinate_x: int | None = None
    coordinate_y: int | None = None


_CHECKING = "Checking the page"
_MOVING_ON = "Moving to the next page"
_MOVED_ON = "moved to the next page"
_NEXT_PAGE_LABELS = frozenset({"next", "next page"})
#: Caption for a step that failed before it picked an action to describe.
STEP_ERROR_CAPTION = "That step failed"


def _navigate_caption(params: _ActionParams, _target: str | None) -> str:
    host = host_of(params.url)
    return f"Opening {host.removeprefix('www.')}" if host else "Opening the page"


def _search_caption(params: _ActionParams, _target: str | None) -> str:
    q = (params.query or params.text or "").strip()
    return f'Searching "{q}"' if q else "Searching"


def _typing_caption(params: _ActionParams, target: str | None) -> str:
    text = (params.text or "").strip()
    if text and target:
        return f'Typing "{_shorten(text)}" into "{_shorten(target)}"'
    if text:
        return f'Typing "{_shorten(text)}"'
    return f'Typing into "{_shorten(target)}"' if target else "Typing"


def _select_dropdown_caption(params: _ActionParams, target: str | None) -> str:
    text = (params.text or "").strip()
    if text:
        return f'Choosing "{text}"'
    return f'Choosing in "{_shorten(target)}"' if target else "Choosing an option"


def _done_caption(params: _ActionParams, _target: str | None) -> str:
    # DoneAction.success defaults to True; the agent sets it False on a run it could not finish.
    if not params.success:
        return "Could not find a way forward on this page"
    # The result message that follows this photo carries the run's answer in
    # full; repeating it here put the whole report on a caption and then again
    # as the next message.
    return "Finished"


def _moves_on(target: str | None) -> bool:
    """Whether clicking target goes to the form's next page."""
    return target is not None and _shorten(target).lower() in _NEXT_PAGE_LABELS


def _click_caption(params: _ActionParams, target: str | None) -> str:
    if _moves_on(target):
        return _MOVING_ON
    if target:
        return f'Clicking "{_shorten(target)}"'
    # A coordinate click resolves no element, so name the point it hit
    # rather than leaving a bare verb with no object at all.
    x, y = params.coordinate_x, params.coordinate_y
    if x is not None and y is not None:
        return f"Clicking at {x}, {y}"
    return "Clicking"


# Actions whose caption depends on the step's params/target.
_DYNAMIC_CAPTIONS: dict[str, Callable[[_ActionParams, str | None], str]] = {
    "navigate": _navigate_caption,
    "search": _search_caption,
    "search_page": _search_caption,
    BROWSER_USE_INPUT_ACTION: _typing_caption,
    "send_keys": _typing_caption,
    "select_dropdown": _select_dropdown_caption,
    "click": _click_caption,
    "done": _done_caption,
}

_SCROLLING = "Scrolling"
_HANDING_OVER = "Handing this step to you"

# Actions whose caption is the same verb every time, regardless of params. Any other action
# (evaluate, write_file, save_as_pdf: the agent's own tooling) reads as checking the page.
_STATIC_CAPTIONS: dict[str, str] = {
    "scroll": _SCROLLING,
    "scroll_to_text": _SCROLLING,
    "switch": "Switching tabs",
    "close": "Closing a tab",
    "upload_file": "Uploading a file",
    "go_back": "Going back",
    "wait": "Waiting for the page",
    BrowserHandoffAction.REQUEST_HUMAN_TAKEOVER: _HANDING_OVER,
    BrowserHandoffAction.SOLVE_CAPTCHA_WITH_HELP: _HANDING_OVER,
}


def describe_action(name: str, params: Mapping[str, object], target: str | None = None) -> str:
    """Return a plain-language phrase for one action, using its real target (the URL it opens, the text it types, the query it searches) so a caption reads like intent, not "Clicking" five times."""
    dynamic = _DYNAMIC_CAPTIONS.get(name)
    if dynamic is not None:
        return dynamic(_ActionParams.model_validate(params), target)
    return _STATIC_CAPTIONS.get(name, _CHECKING)


def caption_from_action_list(actions: list[BrowserAction]) -> str:
    """Return a step's caption from its actions; the fields it fills are named once, where the first is, without their values."""
    fields = [a for a in actions if a.name == BROWSER_USE_INPUT_ACTION]
    parts: list[str] = []
    for action in actions:
        if action.name != BROWSER_USE_INPUT_ACTION:
            parts.append(describe_action(action.name, action.inputs, action.target))
        elif action is fields[0]:
            parts.append(_filled(fields, _FILLING))
    return _dedupe_join(parts)


_FILLING = "Filling"
_FILLED = "Filled"

# How a burst card counts each kind of action it cannot name ("clicked 2 times").
_BURST_COUNTS: dict[str, tuple[str, str]] = {
    "select_dropdown": ("chose 1 option", "chose {n} options"),
    "click": ("clicked once", "clicked {n} times"),
    "send_keys": ("pressed Enter", "pressed Enter {n} times"),
    "scroll": ("scrolled", "scrolled {n} times"),
    "go_back": ("went back", "went back {n} times"),
    "wait": ("waited for the page", "waited for the page"),
}


def burst_caption(actions: list[BrowserAction]) -> str:
    """Return one card's caption for a whole Jev burst: the single action's own caption, else what each kind did."""
    if len(actions) == 1:
        return caption_from_action_list(actions)
    by_kind: dict[str, list[BrowserAction]] = {}
    for action in actions:
        by_kind.setdefault(action.name, []).append(action)
    parts: list[str] = []
    for name, group in by_kind.items():
        if name == "navigate":
            parts.extend(describe_action(a.name, a.inputs, a.target) for a in group)
        elif name == BROWSER_USE_INPUT_ACTION:
            parts.append(_filled(group, _FILLED))
        elif name == "select_dropdown" and all(_option(a) for a in group):
            parts.append("chose " + _join_names([f'"{_option(a)}"' for a in group]))
        elif name == "click" and any(_moves_on(a.target) for a in group):
            parts.append(_MOVED_ON)
        elif name in _BURST_COUNTS:
            one, many = _BURST_COUNTS[name]
            parts.append(one if len(group) == 1 else many.format(n=len(group)))
    text = ", ".join(dict.fromkeys(parts)) or "Looked at the page"
    return text[0].upper() + text[1:]


def _option(action: BrowserAction) -> str:
    return (_ActionParams.model_validate(action.inputs).text or "").strip()


def _filled(fields: list[BrowserAction], verb: str) -> str:
    """Name the fields filled, once each and without their values: "Filling Name, Email and Role"."""
    names = [_shorten(a.target) for a in fields if a.target]
    if names:
        return f"{verb} {_join_names(list(dict.fromkeys(names)))}"
    return f"{verb} a field" if len(fields) == 1 else f"{verb} {len(fields)} fields"


def _join_names(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _dedupe_join(parts: list[str]) -> str:
    # de-dupe consecutive repeats ("Clicking; Clicking" → "Clicking")
    return ", ".join(dict.fromkeys(p for p in parts if p))
