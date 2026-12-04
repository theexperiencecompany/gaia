"""Run the executor's browser steps by element number, each through the driver.

A sequence stops at the first failure, at the first page change (later numbers
belong to the old page), and before any step
irreversible.py calls final: that one is the user's to approve through
browser_submit, which clicks it with click_approved. Every step that ran shows
its own step card.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import hashlib
from typing import TypeVar
from urllib.parse import urlsplit

from pydantic import BaseModel

from app.constants.browser import (
    ALREADY_ON_PAGE,
    DETOUR_REFUSED,
    FILL_TOGETHER,
    GOING_IN_CIRCLES,
    GUESSED_VALUES_HEADER,
    IRREVERSIBLE_REFUSED,
    NO_SNAPSHOT_YET,
    PAGE_CHANGED_STOP,
    PAGE_HELD,
    PAGE_HELD_INVALID,
    PAGE_HELD_MISSING,
    PAGE_STATE_REVISITS,
    SECURITY_WARNING_UNNAMED,
    UNKNOWN_ELEMENT,
    UNREACHABLE,
    USER_ONLY_REFUSED,
    IrreversibleKind,
    JevStop,
    StepOutcome,
)
from app.schemas.browser import BrowserAction
from app.services.browser.approval import SubmitApproval, approved_index
from app.services.browser.cards import photograph, show_step
from app.services.browser.driver.page import BlockingField, PageElement
from app.services.browser.irreversible import (
    Gesture,
    final_kind,
    pressed_gestures,
    typed_gestures,
)
from app.services.browser.jev.adapter import FormField, burst_line, fill_fields, stopped_line
from app.services.browser.jev.loop import BurstResult
from app.services.browser.live import LiveBrowser
from app.services.browser.run_rules import as_written, unreachable, users_site
from app.services.browser.steps import (
    BrowserStep,
    Click,
    Navigate,
    Press,
    Select,
    StepKind,
    Tense,
    Type,
    caption,
    guessed_value,
    step_index,
)
from app.services.browser.user_only import Typed, sign_in_refused, user_only_step
from app.utils.sites import PLACEHOLDER

#: A step of any kind, kept as that kind by what reads it.
_AnyStep = TypeVar("_AnyStep", bound=BaseModel)
_RESULT_MAX_CHARS = 600
#: Hex characters of a step's digest in the run's visits, as page_state keeps its fields'.
_STEP_DIGEST_CHARS = 16
#: The fewest leading typing or choosing steps worth one Jev burst over a step at a time.
_BURST_MIN_FIELDS = 2


async def _final_kind(
    browser: LiveBrowser, step: BrowserStep, element: PageElement | None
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


async def _on_its_field(browser: LiveBrowser, step: _AnyStep) -> _AnyStep:
    """Return a typing step on a label as one on the field it stands for: Browser-Use clears the node it types into."""
    if not isinstance(step, Type):
        return step
    return step.model_copy(update={"index": await browser.driver.labelled_field(step.index)})


async def _target(browser: LiveBrowser, step: BrowserStep) -> PageElement | None:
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
    """What one step did: the line the executor reads, why it failed, whether it left the page.

    A failed step ends its sequence, so whether it left the page is never read.
    """

    line: str
    #: The driver's error, masked and cut; None when the step ran.
    error: str | None = None
    moved: bool = False
    #: The step as its card shows it; None once it failed, which shows no card.
    action: BrowserAction | None = None


async def _run(browser: LiveBrowser, step: BrowserStep, element: PageElement | None) -> _Performed:
    """Run one step through the driver, showing no card yet."""
    driver = browser.driver
    label = element.label if element is not None else None
    before = (await driver.url(), driver.focused_tab())
    outcome = await driver.run_step(step, browser.secrets.sensitive_data() or None)
    action = BrowserAction(name=step.action, inputs=step.inputs(), target=label)
    described = caption([action], Tense.PAST)
    _note_password(browser, step, element)
    if outcome.error:
        failure = browser.secrets.mask(_shorten(outcome.error))
        return _Performed(f"{described}: failed: {failure}", error=failure)
    moved = (await driver.url(), driver.focused_tab()) != before
    _note_guess(browser, step, label)
    detail = f": {browser.secrets.mask(_shorten(outcome.content))}" if outcome.content else ""
    return _Performed(f"{described}{detail}", moved=moved, action=action)


def _note_password(browser: LiveBrowser, step: BrowserStep, element: PageElement | None) -> None:
    """Hold a value typed into a password field as a secret, and its placeholders for the sign-in check."""
    if not (isinstance(step, Type) and element is not None and element.is_password):
        return
    browser.secrets.learn(step.text)
    sent = PLACEHOLDER.findall(step.text)
    browser.record.typed_secrets = sorted({*browser.record.typed_secrets, *sent})


def _note_guess(browser: LiveBrowser, step: BrowserStep, label: str | None) -> None:
    if (guess := guessed_value(step)) is not None:
        browser.record.guesses[label or f"[{step_index(step)}]"] = guess


async def _show_card(browser: LiveBrowser, shown: list[BrowserAction]) -> None:
    driver = browser.driver
    show_step(
        browser,
        caption=caption(shown, Tense.PAST),
        actions=shown,
        url=await driver.url(),
        title=await driver.title(),
        photo=await photograph(browser),
    )


async def _show(browser: LiveBrowser, performed: _Performed) -> None:
    """Show a step that ran as its card; one that failed shows none, since no card may caption it as done."""
    if performed.action is not None:
        await _show_card(browser, [performed.action])


async def _perform(
    browser: LiveBrowser, step: BrowserStep, element: PageElement | None
) -> _Performed:
    """Run one step through the driver and show its step card."""
    performed = await _run(browser, step, element)
    await _show(browser, performed)
    return performed


async def _settle_sign_ins(browser: LiveBrowser, *, moved: bool) -> None:
    """Judge the secrets just sent from the page now (user_only.sign_in_refused); one not answered yet stays pending."""
    record = browser.record
    if not record.typed_secrets:
        return
    refused = sign_in_refused(await browser.driver.sign_in_page(), moved=moved)
    if refused is None:
        return
    if refused:
        record.refused_secrets = sorted({*record.refused_secrets, *record.typed_secrets})
    record.typed_secrets = []


def _count_visit(browser: LiveBrowser, key: str) -> str | None:
    """Count key once more in this run; say the run is going in circles once it repeats too often."""
    visits = browser.this_run().visits
    visits[key] = visits.get(key, 0) + 1
    return _circles_said(browser, visits[key])


async def _going_in_circles(browser: LiveBrowser) -> str | None:
    """Count this run's arrival at the page's state; say the run is going in circles once it repeats too often."""
    return _count_visit(browser, await browser.driver.page_state())


def _commits(step: BrowserStep) -> bool:
    """Whether the step asks the page to go on: a click, or Enter pressed."""
    return isinstance(step, Click) or (
        isinstance(step, Press) and Gesture.ENTER in pressed_gestures(step.keys)
    )


def _held_by(fields: list[BlockingField]) -> str:
    said = [
        PAGE_HELD_MISSING.format(label=field.label)
        if field.missing
        else PAGE_HELD_INVALID.format(label=field.label, message=field.message)
        for field in fields
    ]
    return PAGE_HELD.format(fields="; ".join(said))


async def _held(browser: LiveBrowser, step: BrowserStep, before: str) -> str | None:
    """Judge a step that left the page where it was: going in circles when it changed nothing again, else the fields that hold it."""
    if await browser.driver.page_state() == before:
        # Hashed as page_state hashes field values: a typed value is never kept in the record.
        digest = hashlib.sha256(step.model_dump_json().encode()).hexdigest()[:_STEP_DIGEST_CHARS]
        stuck = _count_visit(browser, f"{digest}@{before}")
        if stuck is not None:
            return stuck
    if not _commits(step):
        return None
    blocking = await browser.driver.blocking_fields()
    return _ended(browser, StepOutcome.HELD, _held_by(blocking)) if blocking else None


def _ended(browser: LiveBrowser, outcome: StepOutcome, said: str) -> str:
    """Return said, keeping outcome as what ended the tool call."""
    browser.outcome = outcome
    return said


def _already_circling(browser: LiveBrowser) -> str | None:
    """Say the run is going in circles when this run already reached one page state too often."""
    visits = browser.this_run().visits
    return _circles_said(browser, max(visits.values())) if visits else None


def _circles_said(browser: LiveBrowser, count: int) -> str | None:
    if count < PAGE_STATE_REVISITS:
        return None
    # The run stop ends the run before its next model call (run_stop.py).
    browser.this_run().went_in_circles = True
    said = GOING_IN_CIRCLES.format(page=browser.record.task, count=count)
    return _ended(browser, StepOutcome.CIRCLING, said)


async def _users_own(
    browser: LiveBrowser, step: BrowserStep, element: PageElement | None
) -> str | None:
    """Return why the step is the user's alone (user_only.py), said for the executor; None when it may run."""
    # A key press acts on no numbered element: it reaches whatever has focus.
    reached = await browser.driver.focused_element() if isinstance(step, Press) else element
    if reached is None:
        return None
    why = user_only_step(
        reached,
        Typed.of(
            step.text,
            guessed=step.guessed,
            said_by_user=browser.owner.said_by_user,
            refused=browser.record.refused_secrets,
        )
        if isinstance(step, Type)
        else None,
    )
    if why is None:
        return None
    await browser.met_user_step(why)
    said = USER_ONLY_REFUSED[why].format(
        index=step_index(step),
        label=reached.label,
        error=reached.error_code or SECURITY_WARNING_UNNAMED,
    )
    return _ended(browser, StepOutcome.USER_ONLY_REFUSED, said)


async def _refusal(
    browser: LiveBrowser, step: BrowserStep, element: PageElement | None
) -> str | None:
    """Return why the step does not run: a detour, the user's own (user_only.py) or a final step (irreversible.py); None when it may."""
    if isinstance(step, Navigate) and (detour := _detour(browser, step.url)) is not None:
        return detour
    if (refused_as_users := await _users_own(browser, step, element)) is not None:
        return refused_as_users
    if (kind := await _final_kind(browser, step, element)) is None:
        return None
    label = element.label if element is not None else ""
    said = IRREVERSIBLE_REFUSED.format(index=step_index(step), label=label, kind=kind.value)
    return _ended(browser, StepOutcome.IRREVERSIBLE_REFUSED, said)


async def _stop_after(
    browser: LiveBrowser, step: BrowserStep, performed: _Performed, before: str, remaining: int
) -> str | None:
    """Judge a step that ran from the page state before it: settle a sign-in it answered, and say why the sequence stops here; None to go on."""
    if not isinstance(step, Type):
        await _settle_sign_ins(browser, moved=performed.moved)
    if not performed.moved:
        return await _held(browser, step, before)
    if (circling := await _going_in_circles(browser)) is not None:
        return circling
    if not remaining:
        return None
    return _ended(browser, StepOutcome.PAGE_CHANGED, PAGE_CHANGED_STOP.format(count=remaining))


#: Why a step does not run, said for the executor; None when it may.
_Refusal = Callable[[LiveBrowser, BrowserStep, PageElement | None], Awaitable[str | None]]


async def run_steps(browser: LiveBrowser, steps: list[BrowserStep]) -> list[str]:
    """Run steps in order (_run_steps); one field filled alone names the page's other empty fields to send together."""
    lines = await _run_steps(browser, steps)
    if browser.outcome is StepOutcome.DONE and (alone := _one_field(steps)) is not None:
        if (together := await _fill_together(browser, alone)) is not None:
            lines.append(together)
    return lines


def _one_field(steps: list[BrowserStep]) -> Type | Select | None:
    """Return the call's only step when it types or chooses one field."""
    match steps:
        case [Type() | Select() as step]:
            return step
    return None


async def _fill_together(browser: LiveBrowser, filled: Type | Select) -> str | None:
    """Say which required fields the page still holds empty, other than the one just filled."""
    element = await browser.driver.element(filled.index)
    just_filled = element.label if element is not None else None
    empty = [
        field.label
        for field in await browser.driver.blocking_fields()
        if field.missing and field.label != just_filled
    ]
    return FILL_TOGETHER.format(fields=", ".join(empty)) if empty else None


async def _run_steps(browser: LiveBrowser, steps: list[BrowserStep]) -> list[str]:
    """Run steps in order until one fails, the page changes, or one is final or the user's own; say what each did.

    Two or more typing or choosing steps leading the call on one form run as one Jev
    burst; a burst Jev declines or stops short of runs them one at a time instead.
    """
    fields = await _form_fields(browser, steps)
    for step, element in fields:
        # Held as a secret before Jev types it, so the burst masks it in all it records.
        _note_password(browser, step, element)
    before = await _where(browser)
    result = await fill_fields(browser, fields) if fields else None
    if result is None:
        return await _run_sequence(browser, steps, _refusal)
    if result.stop is not JevStop.DONE:
        return [stopped_line(result), *await _run_sequence(browser, steps, _refusal)]
    lines = await _filled(browser, fields, result)
    moved = await _where(browser) != before
    rest = steps[len(fields) :]
    if not rest:
        return lines
    if moved:
        changed = PAGE_CHANGED_STOP.format(count=len(rest))
        return [*lines, _ended(browser, StepOutcome.PAGE_CHANGED, changed)]
    return [*lines, *await _run_sequence(browser, rest, _refusal, first=len(fields) + 1)]


async def _form_fields(browser: LiveBrowser, steps: list[BrowserStep]) -> list[FormField]:
    """Return the typing and choosing steps leading steps, on their fields, when they may run as one burst; else none.

    They may when there are at least _BURST_MIN_FIELDS of them, each on a distinctly labelled
    field of one form, and none would be refused run one at a time.
    """
    leading: list[Type | Select] = []
    for step in steps:
        if not isinstance(step, Type | Select):
            break
        leading.append(step)
    if len(leading) < _BURST_MIN_FIELDS or _already_circling(browser) is not None:
        return []
    fields: list[FormField] = []
    for asked in leading:
        step = await _on_its_field(browser, asked)
        try:
            element = await _target(browser, step)
        except _Unrunnable:
            return []
        if element is None or await _refusal(browser, step, element) is not None:
            return []
        fields.append((step, element))
    labels = [element.label.strip() for _, element in fields]
    one_form = len({element.form for _, element in fields}) == 1
    return fields if one_form and all(labels) and len(set(labels)) == len(labels) else []


async def _where(browser: LiveBrowser) -> tuple[str, str | None]:
    return await browser.driver.url(), browser.driver.focused_tab()


async def _filled(browser: LiveBrowser, fields: list[FormField], result: BurstResult) -> list[str]:
    """Record a finished burst as its steps would have been and show it as one card; return its lines."""
    shown: list[BrowserAction] = []
    for step, element in fields:
        _note_guess(browser, step, element.label)
        shown.append(BrowserAction(name=step.action, inputs=step.inputs(), target=element.label))
    await _show_card(browser, shown)
    lines = [
        f"{position}. {caption([action], Tense.PAST)}" for position, action in enumerate(shown, 1)
    ]
    return [*lines, browser.secrets.mask(burst_line(result))]


async def _run_sequence(
    browser: LiveBrowser, steps: list[BrowserStep], refusal: _Refusal, *, first: int = 1
) -> list[str]:
    if (circling := _already_circling(browser)) is not None:
        return [circling]
    lines: list[str] = []
    for position, asked in enumerate(steps, first):
        step = await _on_its_field(browser, asked)
        try:
            element = await _target(browser, step)
        except _Unrunnable as unrunnable:
            lines.append(f"{position}. {_ended(browser, StepOutcome.UNRUNNABLE, str(unrunnable))}")
            break
        if (refused := await refusal(browser, step, element)) is not None:
            lines.append(f"{position}. {refused}")
            break
        before = await browser.driver.page_state()
        performed = await _perform(browser, step, element)
        lines.append(f"{position}. {performed.line}")
        if performed.error is not None:
            browser.outcome = StepOutcome.FAILED
            break
        remaining = len(steps) - (position - first + 1)
        if (stop := await _stop_after(browser, step, performed, before, remaining)) is not None:
            lines.append(stop)
            break
    return lines


def _same_page(current: str, wanted: str) -> bool:
    return current.rstrip("/") == wanted.rstrip("/")


def _detour(browser: LiveBrowser, url: str) -> str | None:
    """Refuse a site the user never gave once their own was unreachable in this run; None when it may open."""
    if browser.this_run().unreachable is None or users_site(url, browser.owner.said_by_user):
        return None
    return _ended(browser, StepOutcome.DETOUR_REFUSED, DETOUR_REFUSED.format(url=url))


async def _load(browser: LiveBrowser, opening: Navigate) -> tuple[_Performed, str | None]:
    """Load the URL, showing no card; return what it did and why the page was not reached (None when it was)."""
    performed = await _run(browser, opening, None)
    return performed, unreachable(await browser.driver.load(), performed.error)


async def open_page(browser: LiveBrowser, opening: Navigate) -> list[str]:
    """Load the URL as the user wrote it; one not reached is tried once more, and a second miss is told as it is.

    The user's own site missed twice ends the run (UNREACHABLE). A browser
    already on that URL is left as it is: a reload would empty the fields it holds.
    """
    opening = opening.model_copy(
        update={"url": as_written(opening.url, browser.owner.said_by_user)}
    )
    if _same_page(await browser.driver.url(), opening.url):
        kept = ALREADY_ON_PAGE.format(url=opening.url)
        return [f"1. {_ended(browser, StepOutcome.ALREADY_ON_PAGE, kept)}"]
    if (circling := _already_circling(browser)) is not None:
        return [circling]
    if (detour := _detour(browser, opening.url)) is not None:
        return [f"1. {detour}"]
    try:
        await _target(browser, opening)
    except _Unrunnable as unrunnable:
        return [f"1. {_ended(browser, StepOutcome.UNRUNNABLE, str(unrunnable))}"]
    performed, missed = await _load(browser, opening)
    if missed is not None:
        performed, missed = await _load(browser, opening)
    opened = [f"1. {performed.line}"]
    if missed is not None:
        browser.outcome = StepOutcome.NOT_REACHED
        return [*opened, *_not_reached(browser, opening.url, missed)]
    await _show(browser, performed)
    if (circling := await _going_in_circles(browser)) is not None:
        return [*opened, circling]
    return opened


def _not_reached(browser: LiveBrowser, url: str, missed: str) -> list[str]:
    """Say a page missed twice; the user's own site ends the run, saying UNREACHABLE."""
    if not users_site(url, browser.owner.said_by_user):
        return []
    said = UNREACHABLE.format(host=urlsplit(url).netloc, error=missed)
    browser.this_run().unreachable = said
    return [said]


async def click_approved(browser: LiveBrowser, approval: SubmitApproval) -> list[str]:
    """Click the final element the user approved, once the live page still shows it; raise ApprovalNoLongerHolds otherwise.

    An approval covers what the click commits, never a step that is the user's alone.
    """
    index = await approved_index(browser, approval)
    return await _run_sequence(browser, [Click(action=StepKind.CLICK, index=index)], _users_own)


def guessed_lines(browser: LiveBrowser) -> list[str]:
    """Say every value the executor guessed so far, for it to list in its reply."""
    if not browser.record.guesses:
        return []
    return [
        GUESSED_VALUES_HEADER,
        *(f"- {field}: {value}" for field, value in browser.record.guesses.items()),
    ]
