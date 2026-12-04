"""Jev inside the executor's loop: the fields of one browser_act call filled in one burst of fast typing.

browser_act hands Jev the typing and choosing steps it was given on one form;
Jev types each value into its labelled field on its own small model, far faster
than a step at a time. The tab Jev drives withholds any final action and any
step that is the user's alone, as browser_act does. What the burst did is said
in browser_act's answer from the burst's own record (burst_line, stopped_line).
"""

from __future__ import annotations

from app.agents.core.background.executor_channel import ExecutorInbox
from app.agents.core.background.run_stop import stop_requested
from app.constants.browser import (
    FORM_GOAL_CHOOSE,
    FORM_GOAL_END,
    FORM_GOAL_JOIN,
    FORM_GOAL_OPENING,
    FORM_GOAL_TYPE,
)
from app.constants.log_tags import LogTag
from app.services.browser.driver.chat_model import build_text_model
from app.services.browser.driver.page import PageElement
from app.services.browser.irreversible import Gesture, final_kind, typed_gestures
from app.services.browser.jev.decision import literals
from app.services.browser.jev.gateway import open_jev_client
from app.services.browser.jev.loop import BurstContext, BurstResult, JevRunner
from app.services.browser.jev.page import (
    FinalStepWithheld,
    JevActionKind,
    JevPage,
    PageAction,
    WithholdFn,
)
from app.services.browser.live import LiveBrowser
from app.services.browser.steps import Select, Type
from app.services.browser.user_only import Typed, user_only_step
from shared.py.wide_events import log

_QUOTE = '"'
_DONE_WHEN = "Every one of those fields shows the value given for it."

#: One field browser_act was asked to fill, with the element it fills.
FormField = tuple[Type | Select, PageElement]


def _gestures(action: PageAction, text: str | None) -> tuple[Gesture, ...]:
    """Return how Jev's action reaches its element: a click, Enter, or the keys its text types (a line break, a space)."""
    if action["kind"] == JevActionKind.CLICK:
        return (Gesture.CLICK,)
    typed = typed_gestures(text) if text is not None else ()
    return (Gesture.ENTER, *typed) if action["kind"] == JevActionKind.ENTER else typed


async def _target(browser: LiveBrowser, action: PageAction) -> PageElement | None:
    """Return the element Jev's action reaches: its node, or for Enter with none, the focused element."""
    if "node" in action:
        return await browser.driver.jev_target(action["node"])
    return await browser.driver.focused_element() if action["kind"] == JevActionKind.ENTER else None


def _withhold(browser: LiveBrowser) -> WithholdFn:
    async def withhold(action: PageAction, text: str | None) -> None:
        gestures = _gestures(action, text)
        target = await _target(browser, action)
        typed = (
            Typed.of(
                text,
                guessed=False,
                said_by_user=browser.owner.said_by_user,
                refused=browser.record.refused_secrets,
            )
            if text is not None
            else None
        )
        if target is not None and (why := user_only_step(target, typed)) is not None:
            await browser.met_user_step(why)
            raise FinalStepWithheld(f'"{action["label"]}" is the user\'s own step ({why.value})')
        kind = final_kind(target, *gestures) if target is not None else None
        if kind is not None:
            raise FinalStepWithheld(f'"{action["label"]}" is a final {kind.value} step')

    return withhold


def _context(browser: LiveBrowser) -> BurstContext:
    """Return what a burst shares with the executor run: a stop of the run stops it, a user message waiting for the executor ends it."""
    owner = browser.owner
    inbox = ExecutorInbox(owner.conversation_id)

    async def stop_asked() -> bool:
        return owner.stream_id is not None and await stop_requested(owner.stream_id)

    async def user_waiting() -> bool:
        return await inbox.count() > 0

    return BurstContext(
        meter=browser.meter,
        secrets=browser.secrets,
        stalls=browser.driver.stalls,
        should_stop=stop_asked,
        user_waiting=user_waiting,
    )


def _goal(fields: list[FormField]) -> str:
    said = [
        FORM_GOAL_TYPE.format(value=step.text, label=element.label)
        if isinstance(step, Type)
        else FORM_GOAL_CHOOSE.format(value=step.option, label=element.label)
        for step, element in fields
    ]
    return f"{FORM_GOAL_OPENING}{FORM_GOAL_JOIN.join(said)}{FORM_GOAL_END}"


def _declined(browser: LiveBrowser, fields: list[FormField], goal: str) -> bool:
    """Whether Jev cannot be handed these values: one breaks the goal's quoting, or names a secret outright."""
    values = [step.text if isinstance(step, Type) else step.option for step, _ in fields]
    if any(_QUOTE in value for value in values):
        return True
    # Jev would type the name itself: a value names a secret only by its placeholder.
    return bool(set(browser.secrets.names).intersection(literals(goal)))


async def fill_fields(browser: LiveBrowser, fields: list[FormField]) -> BurstResult | None:
    """Fill the fields in one Jev burst on the current page; None when Jev declines them."""
    goal = _goal(fields)
    if _declined(browser, fields, goal):
        return None
    if browser.jev_client is None:
        browser.jev_client = await browser.scope.enter_async_context(open_jev_client())
    runner = JevRunner(
        page=JevPage(browser.driver.tab, _withhold(browser)),
        client=browser.jev_client,
        text_model=build_text_model(browser.meter),
        run=_context(browser),
    )
    result = await runner.burst(goal, _DONE_WHEN)
    log.info(
        f"{LogTag.BROWSER} Jev burst",
        stop=result.stop.value,
        fields=len(fields),
        actions=len(result.steps),
    )
    return result


def burst_line(result: BurstResult) -> str:
    """Say what the burst did, action by action, so a field Jev missed or mistook shows."""
    taken = "; ".join(step.describe() for step in result.steps) or "none"
    return f"Jev filled these in one burst. Its actions: {taken}."


def stopped_line(result: BurstResult) -> str:
    """Say that the burst stopped before the fields were filled, so they ran one at a time instead."""
    return (
        f"Jev stopped before filling every field ({result.stop.value}: {result.detail}); "
        "the steps then ran one at a time."
    )
