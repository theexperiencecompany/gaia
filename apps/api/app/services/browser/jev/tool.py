"""What a Jev burst looks like to the executor: its steps as card actions, and the report it reads.

The report is written from the burst's own record: every action, where Jev
ended and why, and that page's text.
"""

from __future__ import annotations

from app.constants.browser import (
    JEV_REPORT_PAGE_TEXT_CHARS,
    BrowserUseAction,
    JevOperation,
    JevStop,
)
from app.schemas.browser import BrowserAction
from app.services.browser.jev.loop import BurstResult, JevStep

# Jev's steps as the Browser-Use actions the card and the thread already know how to name.
_STEP_ACTION = {
    JevOperation.CLICK: BrowserUseAction.CLICK,
    JevOperation.TYPE_TEXT: BrowserUseAction.INPUT,
    JevOperation.SELECT: BrowserUseAction.SELECT_DROPDOWN,
    JevOperation.PRESS_ENTER: BrowserUseAction.SEND_KEYS,
    JevOperation.SCROLL_DOWN: BrowserUseAction.SCROLL,
    JevOperation.SCROLL_UP: BrowserUseAction.SCROLL,
    JevOperation.WAIT: BrowserUseAction.WAIT,
}

_STOP_MEANING = {
    JevStop.DONE: (
        "Jev judged done_when true on the page it ended on. That page is already in your "
        "browser state and its text is below: if they answer the task, finish now."
    ),
    JevStop.BLOCKED: "Jev found nothing on this page that advances the goal.",
    JevStop.NEEDS_INPUT: "The goal gives no value for a field: ask the user, or hand the step over.",
    JevStop.SECRET_WITHHELD: (
        "Nothing was typed: a secret is typed only from its <secret>name</secret> placeholder, "
        "and only on the site it was given for."
    ),
    JevStop.UNFINISHED: (
        "Jev stopped before done_when held and may be partway. Do not hand it the same goal "
        "again: act yourself, or give it a narrower one."
    ),
    JevStop.COVERED: "An overlay or hidden control blocks the target; deal with it yourself.",
    JevStop.UNRESPONSIVE: "The page stopped answering; an input sent just then may or may not have landed.",
    JevStop.LOADING: "The page had not finished loading, so Jev could not read it; nothing was done on it.",
    JevStop.NO_PAGE: "The tab is blank: open the page first.",
    JevStop.USER_MESSAGE: "The user sent a message; read it (it is in your task) before going on.",
    JevStop.STOPPED: "The run is stopping.",
    JevStop.GATEWAY: "Jev could not decide; continue yourself.",
    JevStop.LOAD_STALLED: "The site did not answer in time; the tab stayed on the page before it.",
    JevStop.FIELD_UNFOCUSED: "Clicking the field did not focus it, so nothing was typed.",
    JevStop.TAB_UNAVAILABLE: "The tab Jev was driving is gone or refused it; check which tab is open.",
    JevStop.PAGE_SCRIPT_ERROR: "Jev could not read this page (its script failed here); continue yourself.",
    JevStop.ENGINE_SCRIPT_ERROR: (
        "Jev could not read this page: this browser lacks a feature its script uses; continue yourself."
    ),
    JevStop.FINAL_STEP: (
        "Jev stopped before a final step and did not take it: check the fields, then ask the "
        "user to approve it with browser_submit."
    ),
}


def step_action(step: JevStep) -> BrowserAction:
    name = _STEP_ACTION[step.operation]
    inputs: dict[str, object] = {}
    if step.operation is JevOperation.TYPE_TEXT and step.text is not None:
        inputs["text"] = step.text
    elif step.option is not None:
        inputs["text"] = step.option
    elif step.operation is JevOperation.PRESS_ENTER:
        inputs["keys"] = "Enter"
    target = step.label if step.operation in (JevOperation.CLICK, JevOperation.TYPE_TEXT) else None
    return BrowserAction(name=name, inputs=inputs, target=target)


def _page_lines(result: BurstResult) -> list[str]:
    """Return what the report says of the page Jev ended on: its text, controls left out and hidden frames."""
    lines = [f"Now on: {result.title} ({result.url})"]
    if result.text:
        lines.append(
            f"Visible text of this page, verbatim:\n{result.text[:JEV_REPORT_PAGE_TEXT_CHARS]}"
        )
    else:
        # Said, not left out: an agent once filled the silence with a frame's tag name.
        lines.append("Jev read no visible text on this page.")
    if result.omitted_controls:
        lines.append(
            f"This page has {result.omitted_controls} more controls than Jev reads; it saw "
            "only the first ones in the page's order."
        )
    if result.hidden_frames:
        lines.append(
            "Frames on this page Jev could not read (another site's, or still loading; their "
            "text is not above): " + ", ".join(result.hidden_frames[:5])
        )
    return lines


def report(result: BurstResult) -> str:
    """Return the burst as the agent reads it: why it stopped, what it did, and the page it ended on."""
    lines = [
        f'Jev ran on: "{result.goal}"',
        f'Done when: "{result.done_when}"',
        f"Stopped: {result.stop.value}. {result.detail} {_STOP_MEANING[result.stop]}",
    ]
    if result.steps:
        lines.append(f"Actions ({len(result.steps)}):")
        lines.extend(f"  {n}. {step.describe()}" for n, step in enumerate(result.steps, 1))
    else:
        lines.append("Actions: none.")
    return "\n".join([*lines, *_page_lines(result)])
