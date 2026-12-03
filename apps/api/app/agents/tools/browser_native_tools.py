"""The executor's own browser tools: it drives a live browser call by call.

Each call reaches the conversation's one live browser (services/browser/native),
runs under its lock, and answers with what happened plus the page's snapshot,
of which the executor's context keeps only the newest. browser_submit is the
one destructive tool: the approval system asks the user before it runs.
"""

from __future__ import annotations

from functools import partial
from typing import Annotated

from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import tool
from pydantic import ValidationError
from pydantic_core import ErrorDetails

from app.constants.browser import HandoffMode
from app.constants.browser_native import (
    BROWSER_CLOSED,
    BROWSER_RATE_LIMIT_FEATURE,
    NO_BROWSER_OPEN,
    UNSAFE_URL,
    BrowserEnd,
    IrreversibleKind,
    NativeBrowserTool,
    NativeHandoffKind,
)
from app.decorators import with_doc
from app.decorators.rate_limiting import enforce_tiered_limit
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.models.chat_models import ConversationSource
from app.schemas.browser import BrowserTaskSecret
from app.services.browser.native import cards
from app.services.browser.native.actions import guessed_lines, run_steps
from app.services.browser.native.approval import (
    ApprovalNoLongerHolds,
    SubmitApproval,
    approved_index,
)
from app.services.browser.native.ending import Ending
from app.services.browser.native.handoff import hand_over
from app.services.browser.native.jev import fill
from app.services.browser.native.live import (
    BrowserOwner,
    NativeBrowser,
    attached_browser,
    end_browser,
    open_browser,
)
from app.services.browser.native.read import read_page
from app.services.browser.native.sinks import stream_sink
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
from shared.py.wide_events import log


def _owner(config: RunnableConfig) -> BrowserOwner:
    configurable: AgentConfigurable = agent_configurable(config)
    user_id = configurable.get("user_id")
    # The user's conversation, never the executor's derived thread: the browser is the chat's.
    conversation_id = configurable.get("conversation_id")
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
    return browser.said("\n".join([*lines, *guessed_lines(browser), snapshot]))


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
        task,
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
    return browser.said(snapshot)


@tool(NativeBrowserTool.ACT)
@with_doc(BROWSER_ACT)
async def browser_act(
    config: RunnableConfig,
    steps: list[BrowserStep],
    secrets: dict[str, BrowserTaskSecret] | None = None,
) -> str:
    browser = await attached_browser(_owner(config))
    if browser is None:
        return NO_BROWSER_OPEN
    browser.secrets.add(secrets or {})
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
    kind: Annotated[IrreversibleKind, "The final kind browser_act named when it refused the step."],
    why: Annotated[str, "One plain sentence the user reads: what clicking it does."],
) -> str:
    del why  # what the user read in the approval; the click itself needs only the element
    browser = await attached_browser(_owner(config))
    if browser is None:
        return NO_BROWSER_OPEN
    approval = SubmitApproval(index=index, label=label, site=site, kind=kind)
    async with browser.lock:
        try:
            approved = await approved_index(browser, approval)
        except ApprovalNoLongerHolds as left:
            return str(left)
        lines = await run_steps(browser, [Click(action="click", index=approved)], approved=True)
        snapshot = await take_snapshot(browser)
        await browser.touch()
    return _answer(lines, browser, snapshot)


@tool(NativeBrowserTool.FILL)
@with_doc(BROWSER_FILL)
async def browser_fill(
    config: RunnableConfig,
    goal: str,
    done_when: str,
    secrets: dict[str, BrowserTaskSecret] | None = None,
) -> str:
    browser = await attached_browser(_owner(config))
    if browser is None:
        return NO_BROWSER_OPEN
    browser.secrets.add(secrets or {})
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
    return browser.said(content)


@tool(NativeBrowserTool.HANDOFF)
@with_doc(BROWSER_HANDOFF)
async def browser_handoff(
    config: RunnableConfig, reason: str, kind: NativeHandoffKind, mode: HandoffMode
) -> str:
    browser = await attached_browser(_owner(config))
    if browser is None:
        return NO_BROWSER_OPEN
    async with browser.lock:
        return await hand_over(browser, reason, kind, mode)


@tool(NativeBrowserTool.CLOSE)
@with_doc(BROWSER_CLOSE)
async def browser_close(config: RunnableConfig, summary: str) -> str:
    owner = _owner(config)
    browser = await attached_browser(owner)
    if browser is None:
        return NO_BROWSER_OPEN
    async with browser.lock:
        guessed = guessed_lines(browser)
        ending = Ending(BrowserEnd.CLOSED, browser.secrets.redact(summary))
        await end_browser(owner.conversation_id, ending, stream_sink())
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
