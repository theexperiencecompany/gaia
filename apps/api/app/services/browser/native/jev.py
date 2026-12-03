"""Jev inside the executor's loop: one burst of fast clicks and typing on the page the browser is on.

The executor hands Jev a single-page objective (browser_fill) instead of picking
every field itself; Jev decides each step on its own small model and reports
what it did. The tab Jev drives withholds any final action, as browser_act
does: the burst stops there and the executor asks the user.
"""

from __future__ import annotations

from app.agents.core.background.executor_channel import ExecutorInbox
from app.agents.core.background.run_stop import stop_requested
from app.constants.browser import JEV_GOAL_QUOTES_A_NAME
from app.constants.log_tags import LogTag
from app.services.browser.jev.decision import literals
from app.services.browser.jev.gateway import open_jev_client
from app.services.browser.jev.loop import BurstContext, JevRunner
from app.services.browser.jev.page import FinalStepWithheld, JevPage, PageAction, WithholdFn
from app.services.browser.jev.tool import report, step_action
from app.services.browser.native.actions import typed_value
from app.services.browser.native.cards import photograph, show_step
from app.services.browser.native.driver.chat_model import build_text_model
from app.services.browser.native.driver.page import PageElement
from app.services.browser.native.irreversible import Gesture, final_kind, typed_gestures
from app.services.browser.native.live import NativeBrowser
from app.services.browser.native.steps import Tense, caption
from app.services.browser.native.user_only import user_only_step
from shared.py.wide_events import log

_CLICK = "click"
_ENTER = "enter"


def _gestures(action: PageAction, text: str | None) -> tuple[Gesture, ...]:
    """Return how Jev's action reaches its element: a click, Enter, or the keys its text types (a line break, a space)."""
    if action["kind"] == _CLICK:
        return (Gesture.CLICK,)
    typed = typed_gestures(text) if text is not None else ()
    return (Gesture.ENTER, *typed) if action["kind"] == _ENTER else typed


async def _target(browser: NativeBrowser, action: PageAction) -> PageElement | None:
    """Return the element Jev's action reaches: its node, or for Enter with none, the focused element."""
    if "node" in action:
        return await browser.driver.jev_target(action["node"])
    return await browser.driver.focused_element() if action["kind"] == _ENTER else None


def _withhold(browser: NativeBrowser) -> WithholdFn:
    async def withhold(action: PageAction, text: str | None) -> None:
        gestures = _gestures(action, text)
        target = await _target(browser, action) if gestures else None
        typed = typed_value(browser, text, guessed=False) if text is not None else None
        if target is not None and (why := user_only_step(target, typed)) is not None:
            raise FinalStepWithheld(f'"{action["label"]}" is the user\'s own step ({why.value})')
        kind = final_kind(target, *gestures) if target is not None else None
        if kind is not None:
            raise FinalStepWithheld(f'"{action["label"]}" is a final {kind.value} step')

    return withhold


def _context(browser: NativeBrowser) -> BurstContext:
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


async def fill(browser: NativeBrowser, goal: str, done_when: str) -> str:
    """Run one Jev burst on the current page, show it as one step card, and return Jev's report."""
    if untagged := sorted(set(browser.secrets.names).intersection(literals(goal))):
        # Jev would type the name itself: a goal names a secret only by its placeholder.
        return JEV_GOAL_QUOTES_A_NAME.format(names=", ".join(untagged))
    if (unusable := browser.unusable_secrets(goal)) is not None:
        return unusable
    if browser.jev_client is None:
        browser.jev_client = await browser.scope.enter_async_context(open_jev_client())
    runner = JevRunner(
        page=JevPage(browser.driver.tab, _withhold(browser)),
        client=browser.jev_client,
        text_model=build_text_model(browser.meter),
        run=_context(browser),
    )
    result = await runner.burst(goal, done_when)
    log.info(
        f"{LogTag.BROWSER} Native Jev burst", stop=result.stop.value, actions=len(result.steps)
    )
    if result.steps:
        actions = [step_action(step) for step in result.steps]
        show_step(
            browser,
            caption=caption(actions, Tense.PAST),
            actions=actions,
            url=result.url,
            title=result.title,
            photo=await photograph(browser),
        )
    return report(result)
