"""Browser-Use's action vocabulary: the registry actions GAIA runs, and each executor step as one of them.

Only the driver speaks it: a step's own fields are GAIA's (steps.py), and this
maps them onto the registry action and parameters Browser-Use takes. Pinned to
browser-use==0.11.13.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.services.browser.native.steps import BrowserStep, Select, StepKind, Type


class BrowserUseAction(StrEnum):
    """The Browser-Use registry actions GAIA runs by name: each executor step's, and the page read's."""

    NAVIGATE = "navigate"
    CLICK = "click"
    INPUT = "input"
    SEND_KEYS = "send_keys"
    SELECT_DROPDOWN = "select_dropdown"
    DROPDOWN_OPTIONS = "dropdown_options"
    SCROLL = "scroll"
    GO_BACK = "go_back"
    WAIT = "wait"
    SWITCH = "switch"
    CLOSE = "close"
    EXTRACT = "extract"


@dataclass(frozen=True)
class BrowserUseCall:
    """One Browser-Use registry action by name, with the parameters it takes."""

    name: BrowserUseAction
    params: dict[str, object]


#: The registry action each kind of step runs as.
_STEP_ACTION: dict[StepKind, BrowserUseAction] = {
    StepKind.CLICK: BrowserUseAction.CLICK,
    StepKind.TYPE: BrowserUseAction.INPUT,
    StepKind.SELECT: BrowserUseAction.SELECT_DROPDOWN,
    StepKind.LIST_OPTIONS: BrowserUseAction.DROPDOWN_OPTIONS,
    StepKind.PRESS: BrowserUseAction.SEND_KEYS,
    StepKind.SCROLL: BrowserUseAction.SCROLL,
    StepKind.GO_BACK: BrowserUseAction.GO_BACK,
    StepKind.NAVIGATE: BrowserUseAction.NAVIGATE,
    StepKind.SWITCH_TAB: BrowserUseAction.SWITCH,
    StepKind.CLOSE_TAB: BrowserUseAction.CLOSE,
    StepKind.WAIT: BrowserUseAction.WAIT,
}


def step_call(step: BrowserStep) -> BrowserUseCall:
    """Return the Browser-Use action a step runs as, with only that action's parameters."""
    params = step.inputs()
    if isinstance(step, Type):
        # input replaces what the field held.
        params["clear"] = True
    elif isinstance(step, Select):
        params["text"] = params.pop("option")
    return BrowserUseCall(_STEP_ACTION[step.action], params)


def extract_call(query: str) -> BrowserUseCall:
    """Return the Browser-Use page read that answers query from the page's text."""
    return BrowserUseCall(
        BrowserUseAction.EXTRACT, {"query": query, "extract_links": False, "start_from_char": 0}
    )
