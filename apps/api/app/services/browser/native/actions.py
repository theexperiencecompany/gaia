"""Run the executor's browser steps by element number, each through Browser-Use's own action.

A sequence stops at the first failure, at the first page change (later numbers
belong to the old page, Browser-Use's multi_act rule), and before any step
irreversible.py calls final: that one is the user's to approve through
browser_submit. Every step that ran shows its own step card.
"""

from __future__ import annotations

from time import perf_counter

from app.constants.browser_native import (
    GUESSED_VALUES_HEADER,
    IRREVERSIBLE_REFUSED,
    NO_SNAPSHOT_YET,
    PAGE_CHANGED_STOP,
    UNKNOWN_ELEMENT,
)
from app.schemas.browser import BrowserAction
from app.services.browser.captions import describe_action
from app.services.browser.ledger import CallComponent, ExecutedAction
from app.services.browser.native.cards import photograph, show_step
from app.services.browser.native.driver import PageElement
from app.services.browser.native.irreversible import (
    IrreversibleKind,
    classify_click,
)
from app.services.browser.native.live import NativeBrowser
from app.services.browser.native.steps import (
    BrowserStep,
    Click,
    Press,
    Type,
    guessed_value,
    step_index,
)

#: The key whose press submits the focused field's form, as a casefolded key name.
_ENTER = "enter"
_PASSWORD_TYPE = "password"  # nosec B105 -- an <input> type, not a credential
_RESULT_MAX_CHARS = 600


async def enter_submits(browser: NativeBrowser) -> IrreversibleKind | None:
    """Classify what Enter in the focused field would press: its form's default submit."""
    target = await browser.driver.enter_target()
    return classify_click(target) if target is not None else None


async def _final_kind(
    browser: NativeBrowser, step: BrowserStep, element: PageElement | None
) -> IrreversibleKind | None:
    if isinstance(step, Click) and element is not None:
        return classify_click(element)
    if isinstance(step, Press) and _ENTER in step.keys.casefold():
        return await enter_submits(browser)
    return None


def _shorten(text: str) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= _RESULT_MAX_CHARS:
        return collapsed
    return collapsed[: _RESULT_MAX_CHARS - 1] + "…"


async def run_steps(
    browser: NativeBrowser, steps: list[BrowserStep], *, approved: bool = False
) -> list[str]:
    """Run steps in order until one fails, the page changes or a final step is not approved; say what each did."""
    driver = browser.driver
    lines: list[str] = []
    for position, step in enumerate(steps, 1):
        index = step_index(step)
        element = await driver.element(index) if index is not None else None
        if index is not None and element is None:
            missing = (
                UNKNOWN_ELEMENT.format(index=index) if browser.snapshotted else NO_SNAPSHOT_YET
            )
            lines.append(f"{position}. {missing}")
            break
        label = element.label if element is not None else None
        kind = None if approved else await _final_kind(browser, step, element)
        if kind is not None:
            refused = IRREVERSIBLE_REFUSED.format(index=index, label=label or "", kind=kind.value)
            lines.append(f"{position}. {refused}")
            break
        name, params = step.browser_use, step.browser_use_params()
        before = (await driver.url(), driver.focused_tab())
        started = perf_counter()
        outcome = await driver.act(name, params, browser.secrets.sensitive_data() or None)
        described = describe_action(name, params, label)
        browser.ledger.executed(
            ExecutedAction(
                component=CallComponent.AGENT,
                description=described,
                duration_ms=round((perf_counter() - started) * 1000),
            )
        )
        if isinstance(step, Type) and element is not None and element.input_type == _PASSWORD_TYPE:
            browser.secrets.learn(step.text)
        url = await driver.url()
        show_step(
            browser,
            caption=described,
            actions=[BrowserAction(name=name, inputs=params, target=label)],
            url=url,
            title=await driver.title(),
            photo=await photograph(browser),
        )
        if outcome.error:
            lines.append(
                f"{position}. {described}: failed: {browser.secrets.mask(_shorten(outcome.error))}"
            )
            break
        detail = f": {browser.secrets.mask(_shorten(outcome.content))}" if outcome.content else ""
        lines.append(f"{position}. {described}{detail}")
        if (guess := guessed_value(step)) is not None:
            browser.record.guesses[label or f"[{index}]"] = guess
        remaining = len(steps) - position
        if remaining and (url, driver.focused_tab()) != before:
            lines.append(PAGE_CHANGED_STOP.format(count=remaining))
            break
    return lines


def guessed_lines(browser: NativeBrowser) -> list[str]:
    """Say every value the executor guessed so far, for it to list in its reply."""
    if not browser.record.guesses:
        return []
    return [
        GUESSED_VALUES_HEADER,
        *(f"- {field}: {value}" for field, value in browser.record.guesses.items()),
    ]
