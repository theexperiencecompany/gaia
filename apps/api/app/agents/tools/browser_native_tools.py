"""The executor's own browser tools: it drives a live browser call by call.

Each call reaches the conversation's one live browser (services/browser/native),
runs under its lock, and answers with what happened plus the page's snapshot,
of which the executor's context keeps only the newest. browser_submit is the
one destructive tool: the approval system asks the user before it runs.
"""

from __future__ import annotations

from functools import partial
import time
from typing import Annotated

from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import tool
from pydantic import ValidationError
from pydantic_core import ErrorDetails

from app.constants.browser_native import (
    BROWSER_CLOSED,
    BROWSER_RATE_LIMIT_FEATURE,
    NO_BROWSER_OPEN,
    SUBMIT_LABEL_CHANGED,
    SUBMIT_SITE_CHANGED,
    UNSAFE_URL,
    NativeBrowserTool,
    NativeHandoffKind,
)
from app.constants.log_tags import LogTag
from app.decorators import with_doc
from app.decorators.rate_limiting import enforce_tiered_limit
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.models.chat_models import ConversationSource, SourceCategory
from app.schemas.browser import BrowserTaskSecret
from app.services.analytics_service import capture
from app.services.browser.native import cards
from app.services.browser.native.actions import guessed_lines, run_steps
from app.services.browser.native.handoff import hand_over
from app.services.browser.native.jev import fill
from app.services.browser.native.live import (
    BrowserOwner,
    NativeBrowser,
    attached_browser,
    close_browser,
    open_browser,
)
from app.services.browser.native.read import read_page
from app.services.browser.native.snapshot import take_snapshot
from app.services.browser.native.steps import BrowserStep, Click, Navigate
from app.templates.docstrings.browser_native_docs import (
    BROWSER_ACT,
    BROWSER_CLOSE,
    BROWSER_FILL,
    BROWSER_HANDOFF,
    BROWSER_OPEN,
    BROWSER_READ,
    BROWSER_SNAPSHOT,
    BROWSER_SUBMIT,
)
from app.utils.sites import site_of
from shared.py.analytics import UserId
from shared.py.analytics.catalog.browser import BrowserTaskFinished
from shared.py.wide_events import log


def _owner(config: RunnableConfig) -> BrowserOwner:
    configurable: AgentConfigurable = agent_configurable(config)
    user_id = configurable.get("user_id")
    # The user's conversation, never the executor's derived thread: a handoff is
    # answered by a reply arriving on the conversation id.
    conversation_id = configurable.get("conversation_id") or configurable.get("thread_id")
    if not user_id or not conversation_id:
        raise ValueError("A browser tool ran with no user or conversation in its config.")
    return BrowserOwner(
        user_id=user_id,
        conversation_id=conversation_id,
        root_request_id=configurable.get("root_request_id"),
        source=ConversationSource.coerce(configurable.get("conversation_source")),
        stream_id=configurable.get("stream_id"),
    )


def _answer(lines: list[str], browser: NativeBrowser, snapshot: str) -> str:
    return "\n".join([*lines, *guessed_lines(browser), snapshot])


@tool(NativeBrowserTool.OPEN)
@with_doc(BROWSER_OPEN)
async def browser_open(
    config: RunnableConfig,
    task: str,
    url: str,
    secrets: dict[str, BrowserTaskSecret] | None = None,
) -> str:
    try:
        opening = Navigate(action="navigate", url=url)
    except ValidationError as exc:
        error: ErrorDetails = exc.errors()[0]
        return UNSAFE_URL.format(url=url, error=error["msg"])
    owner = _owner(config)
    browser, created = await open_browser(
        owner,
        url,
        secrets or {},
        charge=partial(enforce_tiered_limit, owner.user_id, BROWSER_RATE_LIMIT_FEATURE),
    )
    log.set(
        browser={
            "operation": "native_open",
            "session_id": browser.host.session_id,
            "created": created,
        }
    )
    async with browser.lock:
        if created:
            cards.show_session(browser, task)
        lines = await run_steps(browser, [opening])
        snapshot = await take_snapshot(browser)
        await browser.touch()
    return _answer(lines, browser, snapshot)


@tool(NativeBrowserTool.SNAPSHOT)
@with_doc(BROWSER_SNAPSHOT)
async def browser_snapshot(config: RunnableConfig) -> str:
    browser = await attached_browser(_owner(config))
    if browser is None:
        return NO_BROWSER_OPEN
    async with browser.lock:
        snapshot = await take_snapshot(browser)
        await browser.touch()
    return snapshot


@tool(NativeBrowserTool.ACT)
@with_doc(BROWSER_ACT)
async def browser_act(config: RunnableConfig, steps: list[BrowserStep]) -> str:
    browser = await attached_browser(_owner(config))
    if browser is None:
        return NO_BROWSER_OPEN
    async with browser.lock:
        lines = await run_steps(browser, steps)
        snapshot = await take_snapshot(browser)
        await browser.touch()
    return _answer(lines, browser, snapshot)


@tool(NativeBrowserTool.SUBMIT)
@with_doc(BROWSER_SUBMIT)
async def browser_submit(
    config: RunnableConfig,
    index: int,
    label: Annotated[str, "The element's exact text in the latest snapshot."],
    site: Annotated[str, "The page's host from the snapshot's URL, e.g. jobs.acme.com."],
    why: Annotated[str, "One plain sentence the user reads: what clicking it does."],
) -> str:
    del why  # what the user read in the approval; the click itself needs only the element
    browser = await attached_browser(_owner(config))
    if browser is None:
        return NO_BROWSER_OPEN
    async with browser.lock:
        # The approval showed label and site: click only if the page still matches both.
        actual = site_of(await browser.driver.url())
        if actual is None or actual != site_of(site):
            return SUBMIT_SITE_CHANGED.format(site=site, actual=actual)
        element = await browser.driver.element(index)
        if element is None or element.label.strip() != label.strip():
            actual = element.label if element is not None else ""
            return SUBMIT_LABEL_CHANGED.format(index=index, actual=actual, label=label)
        lines = await run_steps(browser, [Click(action="click", index=index)], approved=True)
        snapshot = await take_snapshot(browser)
        await browser.touch()
    return _answer(lines, browser, snapshot)


@tool(NativeBrowserTool.FILL)
@with_doc(BROWSER_FILL)
async def browser_fill(config: RunnableConfig, goal: str, done_when: str) -> str:
    browser = await attached_browser(_owner(config))
    if browser is None:
        return NO_BROWSER_OPEN
    async with browser.lock:
        burst = await fill(browser, goal, done_when)
        snapshot = await take_snapshot(browser)
        await browser.touch()
    return _answer([burst], browser, snapshot)


@tool(NativeBrowserTool.READ)
@with_doc(BROWSER_READ)
async def browser_read(config: RunnableConfig, query: str) -> str:
    browser = await attached_browser(_owner(config))
    if browser is None:
        return NO_BROWSER_OPEN
    async with browser.lock:
        content = await read_page(browser, query)
        await browser.touch()
    return content


@tool(NativeBrowserTool.HANDOFF)
@with_doc(BROWSER_HANDOFF)
async def browser_handoff(config: RunnableConfig, reason: str, kind: NativeHandoffKind) -> str:
    browser = await attached_browser(_owner(config))
    if browser is None:
        return NO_BROWSER_OPEN
    # Not under the lock for the wait: the user may take minutes, and nothing else acts meanwhile.
    note = await hand_over(browser, reason, kind)
    async with browser.lock:
        snapshot = await take_snapshot(browser)
        await browser.touch()
    return f"{note}\n{snapshot}"


@tool(NativeBrowserTool.CLOSE)
@with_doc(BROWSER_CLOSE)
async def browser_close(config: RunnableConfig, summary: str) -> str:
    browser = await attached_browser(_owner(config))
    if browser is None:
        return NO_BROWSER_OPEN
    async with browser.lock:
        guessed = guessed_lines(browser)
        await cards.show_result(browser, summary)
        await close_browser(browser)
    log.info(f"{LogTag.BROWSER} Native browser closed", steps=browser.record.steps)
    owner = browser.owner
    capture(
        UserId(owner.user_id),
        BrowserTaskFinished(
            steps=browser.record.steps,
            duration_ms=round((time.time() - browser.record.opened_at) * 1000),
            source=SourceCategory.from_source(owner.source).value if owner.source else None,
        ),
    )
    return "\n".join([BROWSER_CLOSED, *guessed])


NATIVE_BROWSER_TOOLS = [
    browser_open,
    browser_snapshot,
    browser_act,
    browser_submit,
    browser_fill,
    browser_read,
    browser_handoff,
    browser_close,
]
