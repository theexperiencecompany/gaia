"""Run the executor's browser steps by element number, each through Browser-Use's own action.

A sequence stops at the first failure, at the first page change (later numbers
belong to the old page, Browser-Use's multi_act rule), and before any step
irreversible.py calls final: that one is the user's to approve through
browser_submit, which clicks it with click_approved. Every step that ran shows
its own step card.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.constants.browser_native import (
    GUESSED_VALUES_HEADER,
    IRREVERSIBLE_REFUSED,
    NO_SNAPSHOT_YET,
    PAGE_CHANGED_STOP,
    SECURITY_WARNING_UNNAMED,
    UNKNOWN_ELEMENT,
    USER_ONLY_REFUSED,
    IrreversibleKind,
)
from app.schemas.browser import BrowserAction
from app.services.browser.native.approval import SubmitApproval, approved_index
from app.services.browser.native.cards import photograph, show_step
from app.services.browser.native.driver.page import PageElement
from app.services.browser.native.irreversible import (
    Gesture,
    final_kind,
    pressed_gestures,
    typed_gestures,
)
from app.services.browser.native.live import NativeBrowser
from app.services.browser.native.steps import (
    BrowserStep,
    Click,
    Navigate,
    Press,
    Tense,
    Type,
    caption,
    guessed_value,
    step_index,
)
from app.services.browser.native.user_only import user_only_step

_PASSWORD_TYPE = "password"  # nosec B105 -- an <input> type, not a credential
_RESULT_MAX_CHARS = 600


async def _final_kind(
    browser: NativeBrowser, step: BrowserStep, element: PageElement | None
) -> IrreversibleKind | None:
    """Return what the step commits: a click on its element, a key typed into it, or keys pressed on the focused one."""
    if isinstance(step, Click) and element is not None:
        return final_kind(element, Gesture.CLICK)
    if isinstance(step, Type) and element is not None:
        return final_kind(element, *typed_gestures(step.text))
    if isinstance(step, Press) and (gestures := pressed_gestures(step.keys)):
        focused = await browser.driver.focused_element()
        return final_kind(focused, *gestures) if focused is not None else None
    return None


def _shorten(text: str) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= _RESULT_MAX_CHARS:
        return collapsed
    return collapsed[: _RESULT_MAX_CHARS - 1] + "…"


class _Unrunnable(Exception):
    """A step that cannot run here: a secret this process does not hold, or a number the page lacks."""


async def _on_its_field(browser: NativeBrowser, step: BrowserStep) -> BrowserStep:
    """Return a typing step on a label as one on the field it stands for: Browser-Use clears the node it types into."""
    if not isinstance(step, Type):
        return step
    return step.model_copy(update={"index": await browser.driver.labelled_field(step.index)})


async def _target(browser: NativeBrowser, step: BrowserStep) -> PageElement | None:
    """Return the element the step acts on, None for a step on none; raise _Unrunnable when it cannot run."""
    if (unusable := browser.unusable_secrets(step.model_dump_json())) is not None:
        raise _Unrunnable(unusable)
    index = step_index(step)
    if index is None:
        return None
    element = await browser.driver.element(index)
    if element is None:
        raise _Unrunnable(
            UNKNOWN_ELEMENT.format(index=index) if browser.snapshotted else NO_SNAPSHOT_YET
        )
    return element


@dataclass(frozen=True)
class _Performed:
    """What one step did: the line the executor reads, whether it failed, whether it left the page."""

    line: str
    failed: bool
    moved: bool


async def _perform(
    browser: NativeBrowser, step: BrowserStep, element: PageElement | None
) -> _Performed:
    """Run one step through Browser-Use's own action and show its step card."""
    driver = browser.driver
    label = element.label if element is not None else None
    name, params = step.browser_use, step.browser_use_params()
    before = (await driver.url(), driver.focused_tab())
    outcome = await driver.act(name, params, browser.secrets.sensitive_data() or None)
    action = BrowserAction(name=name, inputs=params, target=label)
    described = caption([action], Tense.PAST)
    if isinstance(step, Type) and element is not None and element.input_type == _PASSWORD_TYPE:
        browser.secrets.learn(step.text)
    url = await driver.url()
    show_step(
        browser,
        caption=described,
        actions=[action],
        url=url,
        title=await driver.title(),
        photo=await photograph(browser),
    )
    moved = (url, driver.focused_tab()) != before
    if outcome.error:
        failure = browser.secrets.mask(_shorten(outcome.error))
        return _Performed(f"{described}: failed: {failure}", failed=True, moved=moved)
    if (guess := guessed_value(step)) is not None:
        browser.record.guesses[label or f"[{step_index(step)}]"] = guess
    detail = f": {browser.secrets.mask(_shorten(outcome.content))}" if outcome.content else ""
    return _Performed(f"{described}{detail}", failed=False, moved=moved)


async def _users_own(
    browser: NativeBrowser, step: BrowserStep, element: PageElement | None
) -> str | None:
    """Return why the step is the user's alone (user_only.py), said for the executor; None when it may run."""
    reached = (
        await browser.driver.focused_element()
        if isinstance(step, Press) and element is None
        else element
    )
    if reached is None:
        return None
    why = user_only_step(reached, typed_guess=guessed_value(step) is not None)
    if why is None:
        return None
    return USER_ONLY_REFUSED[why].format(
        index=step_index(step),
        label=reached.label,
        error=reached.error_code or SECURITY_WARNING_UNNAMED,
    )


async def run_steps(browser: NativeBrowser, steps: list[BrowserStep]) -> list[str]:
    """Run steps in order until one fails, the page changes, or one is final or the user's own; say what each did."""
    lines: list[str] = []
    for position, asked in enumerate(steps, 1):
        step = await _on_its_field(browser, asked)
        try:
            element = await _target(browser, step)
        except _Unrunnable as unrunnable:
            lines.append(f"{position}. {unrunnable}")
            break
        if (refused_as_users := await _users_own(browser, step, element)) is not None:
            lines.append(f"{position}. {refused_as_users}")
            break
        if (kind := await _final_kind(browser, step, element)) is not None:
            label = element.label if element is not None else ""
            refused = IRREVERSIBLE_REFUSED.format(
                index=step_index(step), label=label, kind=kind.value
            )
            lines.append(f"{position}. {refused}")
            break
        performed = await _perform(browser, step, element)
        lines.append(f"{position}. {performed.line}")
        remaining = len(steps) - position
        if performed.failed:
            break
        if remaining and performed.moved:
            lines.append(PAGE_CHANGED_STOP.format(count=remaining))
            break
    return lines


async def open_page(browser: NativeBrowser, opening: Navigate) -> list[str]:
    """Load the URL exactly as given; a load that fails is tried once more, and a second failure is told as it is."""
    try:
        await _target(browser, opening)
    except _Unrunnable as unrunnable:
        return [f"1. {unrunnable}"]
    performed = await _perform(browser, opening, None)
    if performed.failed:
        performed = await _perform(browser, opening, None)
    return [f"1. {performed.line}"]


async def click_approved(browser: NativeBrowser, approval: SubmitApproval) -> str:
    """Click the final element the user approved, once the live page still shows it; raise ApprovalNoLongerHolds otherwise."""
    index = await approved_index(browser, approval)
    step = Click(action="click", index=index)
    performed = await _perform(browser, step, await _target(browser, step))
    return f"1. {performed.line}"


def guessed_lines(browser: NativeBrowser) -> list[str]:
    """Say every value the executor guessed so far, for it to list in its reply."""
    if not browser.record.guesses:
        return []
    return [
        GUESSED_VALUES_HEADER,
        *(f"- {field}: {value}" for field, value in browser.record.guesses.items()),
    ]
