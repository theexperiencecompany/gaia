"""The executor's own browser tools: it drives a live browser call by call.

Each call holds the conversation's one live browser (services/browser/live.py) in
one frame, _driving, and answers with what happened plus the page's snapshot,
of which the executor's context keeps only the newest. browser_submit is the
one destructive tool: the approval system asks the user before it runs.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from typing import Annotated

from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import tool
from pydantic import ValidationError
from pydantic_core import ErrorDetails

from app.constants.browser import (
    BROWSER_CLOSED,
    BROWSER_LOGGED_RESULTS,
    BROWSER_RATE_LIMIT_FEATURE,
    NO_BROWSER_OPEN,
    SUBMIT_DONE_CHECK,
    UNSAFE_URL,
    BrowserEnd,
    BrowserTool,
    HandoffKind,
    HandoffMode,
    StepOutcome,
)
from app.decorators import with_doc
from app.decorators.rate_limiting import enforce_tiered_limit
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.models.chat_models import ConversationSource
from app.schemas.browser import BrowserSecret
from app.services.browser import cards
from app.services.browser.actions import (
    click_approved,
    guessed_lines,
    open_page,
    run_steps,
)
from app.services.browser.approval import ApprovalNoLongerHolds, SubmitApproval
from app.services.browser.ending import Ending
from app.services.browser.exceptions import BrowserNotOpen
from app.services.browser.handoff import hand_over
from app.services.browser.live import (
    BrowserOwner,
    LiveBrowser,
    attached_browser,
    end_browser,
    open_browser,
)
from app.services.browser.read import read_page
from app.services.browser.sinks import stream_sink
from app.services.browser.snapshot import take_snapshot
from app.services.browser.steps import BrowserStep, Navigate, StepKind
from app.services.browser.store import BrowserToolCall
from app.templates.docstrings.browser_docs import (
    BROWSER_ACT,
    BROWSER_CLOSE,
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
        said_by_user=(
            *(configurable.get("user_messages") or []),
            *filter(None, [configurable.get("user_request")]),
        ),
        unattended=configurable.get("execution_mode") == "background",
    )


def _answer(tool: BrowserTool, lines: list[str], browser: LiveBrowser, snapshot: str) -> str:
    return _said(tool, browser, "\n".join([*lines, *guessed_lines(browser), snapshot]))


def _said(tool: BrowserTool, browser: LiveBrowser, text: str) -> str:
    """Return the tool's answer, logging what ended the call and the answer's length, never its text."""
    said = browser.said(text)
    run = browser.this_run()
    called = BrowserToolCall(tool=tool.value, outcome=browser.outcome.value, chars=len(said))
    run.tool_calls = [*run.tool_calls, called][-BROWSER_LOGGED_RESULTS:]
    log.set_ns("browser", tool_results=[call.model_dump(mode="json") for call in run.tool_calls])
    browser.outcome = StepOutcome.DONE
    return said


@asynccontextmanager
async def _driving(config: RunnableConfig) -> AsyncIterator[LiveBrowser]:
    """Hold the conversation's open browser for one tool call; raise BrowserNotOpen when there is none."""
    browser = await attached_browser(_owner(config))
    if browser is None:
        raise BrowserNotOpen(NO_BROWSER_OPEN)
    async with browser.in_use():
        await cards.show_session(browser, browser.record.task)
        yield browser


@tool(BrowserTool.OPEN)
@with_doc(BROWSER_OPEN)
async def browser_open(
    config: RunnableConfig,
    task: str,
    url: str,
    secrets: dict[str, BrowserSecret] | None = None,
) -> str:
    try:
        opening = Navigate(action=StepKind.NAVIGATE, url=url)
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
            "operation": "browser_open",
            "session_id": browser.host.session_id,
            "created": created,
        }
    )
    async with browser.in_use():
        await cards.show_session(browser, task)
        lines = await open_page(browser, opening)
        snapshot = await take_snapshot(browser)
    return _answer(BrowserTool.OPEN, lines, browser, snapshot)


@tool(BrowserTool.SNAPSHOT)
@with_doc(BROWSER_SNAPSHOT)
async def browser_snapshot(config: RunnableConfig) -> str:
    async with _driving(config) as browser:
        snapshot = await take_snapshot(browser)
        browser.outcome = StepOutcome.SNAPSHOT
    return _said(BrowserTool.SNAPSHOT, browser, snapshot)


@tool(BrowserTool.ACT)
@with_doc(BROWSER_ACT)
async def browser_act(
    config: RunnableConfig,
    steps: list[BrowserStep],
    secrets: dict[str, BrowserSecret] | None = None,
) -> str:
    async with _driving(config) as browser:
        browser.secrets.add(secrets or {})
        lines = await run_steps(browser, steps)
        snapshot = await take_snapshot(browser)
    return _answer(BrowserTool.ACT, lines, browser, snapshot)


@tool(BrowserTool.SUBMIT)
@with_doc(BROWSER_SUBMIT)
async def browser_submit(
    config: RunnableConfig,
    index: int,
    label: Annotated[str, "The element's exact text in the latest snapshot."],
    site: Annotated[str, "The page's host from the snapshot's URL, e.g. jobs.acme.com."],
    why: Annotated[str, "One plain sentence the user reads: what clicking it does."],
) -> str:
    del why  # what the user read in the approval; the click itself needs only the element
    approval = SubmitApproval(index=index, label=label, site=site)
    async with _driving(config) as browser:
        try:
            lines = await click_approved(browser, approval)
        except ApprovalNoLongerHolds as left:
            browser.outcome = StepOutcome.APPROVAL_NO_LONGER_HOLDS
            return _said(BrowserTool.SUBMIT, browser, str(left))
        went_through = browser.outcome is StepOutcome.DONE
        snapshot = await take_snapshot(browser)
    if went_through:
        snapshot = f"{snapshot}\n{SUBMIT_DONE_CHECK}"
    return _answer(BrowserTool.SUBMIT, lines, browser, snapshot)


@tool(BrowserTool.READ)
@with_doc(BROWSER_READ)
async def browser_read(config: RunnableConfig, query: str) -> str:
    async with _driving(config) as browser:
        content = await read_page(browser, query)
    return _said(BrowserTool.READ, browser, content)


@tool(BrowserTool.HANDOFF)
@with_doc(BROWSER_HANDOFF)
async def browser_handoff(
    config: RunnableConfig, reason: str, kind: HandoffKind, mode: HandoffMode
) -> str:
    async with _driving(config) as browser:
        handed = await hand_over(browser, reason, kind, mode)
    return _said(BrowserTool.HANDOFF, browser, handed)


@tool(BrowserTool.CLOSE)
@with_doc(BROWSER_CLOSE)
async def browser_close(config: RunnableConfig, summary: str) -> str:
    async with _driving(config) as browser:
        guessed = guessed_lines(browser)
        ending = Ending(BrowserEnd.CLOSED, browser.secrets.redact(summary))
        await end_browser(browser.owner.conversation_id, ending, stream_sink())
    return "\n".join([BROWSER_CLOSED, *guessed])


tools = [
    browser_open,
    browser_snapshot,
    browser_act,
    browser_submit,
    browser_read,
    browser_handoff,
    browser_close,
]
