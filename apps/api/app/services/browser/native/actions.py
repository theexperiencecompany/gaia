"""Run the executor's browser steps by element number, each through Browser-Use's own action.

A sequence stops at the first failure, at the first page change (later numbers
belong to the old page, Browser-Use's multi_act rule), and before any step
irreversible.py calls final: that one is the user's to approve through
browser_submit. Every step that ran shows its own step card.
"""

from __future__ import annotations

from time import perf_counter

from pydantic import BaseModel, TypeAdapter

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
    classify_label,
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

#: The key whose press submits the focused field's form.
_ENTER = "Enter"
_PASSWORD_TYPE = "password"  # nosec B105 -- an <input> type, not a credential
_RESULT_MAX_CHARS = 600
# The focused field's form: its default button's label, and how many fields it has.
_ENTER_TARGET_SCRIPT = """(() => {
  const el = document.activeElement;
  const form = el && el.form;
  if (!form || el.tagName === 'TEXTAREA') return null;
  const button = form.querySelector(
    'button[type=submit], button:not([type]), input[type=submit], input[type=image]');
  const label = button ? (button.innerText || button.value ||
    button.getAttribute('aria-label') || '').trim() : '';
  const fields = form.querySelectorAll('input:not([type=hidden]), select, textarea').length;
  return {label, fields};
})()"""
#: A form this small (a search box, a code field) submits nothing final on Enter.
_SHORT_FORM_FIELDS = 3


class _EnterTarget(BaseModel):
    label: str
    fields: int


_ENTER_TARGET: TypeAdapter[_EnterTarget | None] = TypeAdapter(_EnterTarget | None)


async def enter_submits(browser: NativeBrowser) -> IrreversibleKind | None:
    """Classify what Enter in the focused field would submit: its form's default button."""
    target = _ENTER_TARGET.validate_python(await browser.driver.evaluate(_ENTER_TARGET_SCRIPT))
    if target is None:
        return None
    if target.label:
        return classify_label(target.label)
    return IrreversibleKind.SUBMIT if target.fields > _SHORT_FORM_FIELDS else None


async def _final_kind(
    browser: NativeBrowser, step: BrowserStep, element: PageElement | None
) -> IrreversibleKind | None:
    if isinstance(step, Click) and element is not None:
        return classify_click(element)
    if isinstance(step, Press) and _ENTER in step.keys:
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
            browser.guesses[label or f"[{index}]"] = guess
        remaining = len(steps) - position
        if remaining and (url, driver.focused_tab()) != before:
            lines.append(PAGE_CHANGED_STOP.format(count=remaining))
            break
    return lines


def guessed_lines(browser: NativeBrowser) -> list[str]:
    """Say every value the executor guessed so far, for it to list in its reply."""
    if not browser.guesses:
        return []
    return [
        GUESSED_VALUES_HEADER,
        *(f"- {field}: {value}" for field, value in browser.guesses.items()),
    ]
