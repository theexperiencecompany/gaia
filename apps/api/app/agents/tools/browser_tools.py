"""The executor's own browser tools: it drives a live browser with Python, cell by cell.

Each call holds one of the conversation's live browsers, by name (services/browser/live.py), in
one frame, _driving. browser_python runs the executor's code in the user's sandbox
through browser-use's REPL, attached to the browser host's gated CDP route; the gate
stops a final step, and browser_submit (the one tool the approval system asks the
user about) lets that one step through.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from functools import partial
import time
from typing import Annotated
from urllib.parse import urlsplit

from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import tool

from app.agents.llm.multimodal import ContentBlock, extract_text_content, text_content_block
from app.constants.browser import (
    ALREADY_ON_PAGE,
    BROWSER_CLOSED,
    BROWSER_LOGGED_RESULTS,
    BROWSER_RATE_LIMIT_FEATURE,
    NO_BROWSER_OPEN,
    SUBMIT_APPROVED,
    SUBMIT_NOT_PERMITTABLE,
    UNREACHABLE,
    UNSAFE_URL,
    WORKER_BROWSER_UNNAMED,
    BrowserEnd,
    BrowserTool,
    HandoffKind,
    HandoffMode,
)
from app.constants.general import SPAWN_THREAD_PREFIX
from app.decorators import with_doc
from app.decorators.rate_limiting import enforce_tiered_limit
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.models.chat_models import ConversationSource
from app.schemas.browser import BrowserSecret
from app.services.browser import cards, host_client
from app.services.browser.ending import Ending
from app.services.browser.exceptions import BrowserHostConflict, BrowserNotOpen
from app.services.browser.handoff import hand_over
from app.services.browser.live import (
    BrowserOwner,
    LiveBrowser,
    attached_browser,
    end_browser,
    open_browser,
)
from app.services.browser.python_cell import run_python
from app.services.browser.run_rules import (
    as_written,
    refused,
    time_warning,
    unreachable,
    users_site,
)
from app.services.browser.sandbox_runner import navigation_cell, prepare_sandbox, start_cell_runner
from app.services.browser.sinks import stream_sink
from app.services.browser.store import BrowserToolCall
from app.services.remembered_files import memories_off
from app.templates.docstrings.browser_docs import (
    BROWSER_CLOSE,
    BROWSER_HANDOFF,
    BROWSER_NAME,
    BROWSER_OPEN,
    BROWSER_PYTHON,
    BROWSER_SUBMIT,
    STEP_CAPTION,
)
from app.utils.url_safety import assert_safe_url_shape
from shared.py.wide_events import log

#: A page not reached is tried once more before it is told as it is.
_OPEN_ATTEMPTS = 2

#: Which of the chat's browsers a tool drives.
BrowserName = Annotated[str | None, BROWSER_NAME]


def _owner(config: RunnableConfig, browser: str | None) -> BrowserOwner:
    configurable: AgentConfigurable = agent_configurable(config)
    user_id = configurable.get("user_id")
    # The user's conversation, never the executor's derived thread: the browser is the chat's.
    conversation_id = configurable.get("conversation_id")
    if not user_id or not conversation_id:
        raise ValueError("A browser tool ran with no user or conversation in its config.")
    thread_id = configurable.get("thread_id")
    worker = thread_id is not None and thread_id.startswith(SPAWN_THREAD_PREFIX)
    name = " ".join((browser or "").split()) or None
    if worker and name is None:
        raise BrowserNotOpen(WORKER_BROWSER_UNNAMED)
    said = configurable.get("user_messages") or []
    return BrowserOwner(
        user_id=user_id,
        conversation_id=conversation_id,
        root_request_id=configurable.get("root_request_id"),
        source=ConversationSource.coerce(configurable.get("conversation_source")),
        stream_id=configurable.get("stream_id"),
        # With no words of theirs, the request is a title GAIA gave after what it read.
        said_by_user=(*said, *filter(None, [configurable.get("user_request")])) if said else (),
        unattended=configurable.get("execution_mode") == "background",
        memories_off=memories_off(config),
        browser=name,
        worker=worker,
    )


def _said(
    tool: BrowserTool, browser: LiveBrowser, answer: str | list[ContentBlock]
) -> str | list[ContentBlock]:
    """Return the tool's answer, led by any resume note and followed once by a time warning, logging its length, never its text."""
    note = browser.take_resume_note()
    said: str | list[ContentBlock] = answer
    if note is not None:
        said = (
            f"{note}\n{answer}" if isinstance(answer, str) else [text_content_block(note), *answer]
        )
    run = browser.this_run()
    if not run.warned and (warning := time_warning(run.started_at, time.time())) is not None:
        run.warned = True
        said = [*_blocks(said), text_content_block(warning)]
        log.set_ns("browser", time_warned=True)
    chars = len(extract_text_content(said))
    called = BrowserToolCall(tool=tool, chars=chars)
    run.tool_calls = [*run.tool_calls, called][-BROWSER_LOGGED_RESULTS:]
    log.set_ns("browser", tool_results=[call.model_dump(mode="json") for call in run.tool_calls])
    return said


@asynccontextmanager
async def _driving(config: RunnableConfig, name: str | None) -> AsyncGenerator[LiveBrowser]:
    """Hold the conversation's open browser of this name for one tool call; raise BrowserNotOpen when there is none."""
    browser = await attached_browser(_owner(config, name))
    if browser is None:
        raise BrowserNotOpen(NO_BROWSER_OPEN)
    async with browser.in_use():
        await cards.show_session(browser, browser.record.task)
        yield browser


async def _open_page(browser: LiveBrowser, url: str, goal: str) -> str | list[ContentBlock]:
    """Open url, once more when it was not reached or was turned away; the user's own site missed twice ends the run (run_stop)."""
    host = browser.host
    for _attempt in range(_OPEN_ATTEMPTS):
        opened = await run_python(browser, navigation_cell(url), goal)
        load = await host_client.read_load(host)
        missed, turned_away = unreachable(load), refused(load)
        if missed is None and turned_away is None:
            return opened
    if turned_away is not None:
        return [*_blocks(opened), text_content_block(turned_away)]
    if not users_site(url, browser.owner.said_by_user):
        return opened
    said = UNREACHABLE.format(host=urlsplit(url).netloc, error=missed)
    browser.this_run().unreachable = said
    return [*_blocks(opened), text_content_block(said)]


def _blocks(said: str | list[ContentBlock]) -> list[ContentBlock]:
    return [text_content_block(said)] if isinstance(said, str) else said


@tool(BrowserTool.OPEN)
@with_doc(BROWSER_OPEN)
async def browser_open(
    config: RunnableConfig,
    task: str,
    url: str,
    goal: Annotated[str, STEP_CAPTION],
    secrets: dict[str, BrowserSecret] | None = None,
    browser: BrowserName = None,
) -> str | list[ContentBlock]:
    try:
        assert_safe_url_shape(url)
    except ValueError as exc:
        return UNSAFE_URL.format(url=url, error=str(exc))
    owner = _owner(config, browser)
    url = as_written(url, owner.said_by_user)
    (driven, created), _ = await asyncio.gather(
        open_browser(
            owner,
            url,
            task,
            secrets or {},
            charge=partial(enforce_tiered_limit, owner.user_id, BROWSER_RATE_LIMIT_FEATURE),
        ),
        prepare_sandbox(owner.user_id),
    )
    log.set(
        browser={
            "operation": "browser_open",
            "session_id": driven.host.session_id,
            "created": created,
        }
    )
    async with driven.in_use():
        shown = cards.show_session(driven, task)
        if created:
            await asyncio.gather(
                shown,
                start_cell_runner(
                    owner.user_id,
                    owner.key,
                    driven.host,
                    hide_memories=owner.memories_off,
                ),
            )
        else:
            await shown
        if (await driven.url()).removesuffix("/") == url.removesuffix("/"):
            return _said(BrowserTool.OPEN, driven, ALREADY_ON_PAGE.format(url=url))
        opened = await _open_page(driven, url, goal)
    return _said(BrowserTool.OPEN, driven, opened)


@tool(BrowserTool.PYTHON)
@with_doc(BROWSER_PYTHON)
async def browser_python(
    config: RunnableConfig,
    code: str,
    goal: Annotated[str, STEP_CAPTION],
    browser: BrowserName = None,
) -> str | list[ContentBlock]:
    async with _driving(config, browser) as driven:
        answer = await run_python(driven, code, goal)
    return _said(BrowserTool.PYTHON, driven, answer)


@tool(BrowserTool.SUBMIT)
@with_doc(BROWSER_SUBMIT)
async def browser_submit(
    config: RunnableConfig,
    refusal_id: Annotated[str, "The refusal_id browser_python gave for the stopped step."],
    why: Annotated[str, "One plain sentence the user reads: what the step does."],
    browser: BrowserName = None,
) -> str | list[ContentBlock]:
    del why  # what the user read in the approval; the permit itself needs only the refusal
    async with _driving(config, browser) as driven:
        if driven.record.carry_approval(refusal_id):
            return _said(BrowserTool.SUBMIT, driven, SUBMIT_APPROVED)
        host = driven.host
        try:
            await host_client.permit_refusal(host, refusal_id)
        except BrowserHostConflict:
            return _said(BrowserTool.SUBMIT, driven, SUBMIT_NOT_PERMITTABLE)
    return _said(BrowserTool.SUBMIT, driven, SUBMIT_APPROVED)


@tool(BrowserTool.HANDOFF)
@with_doc(BROWSER_HANDOFF)
async def browser_handoff(
    config: RunnableConfig,
    reason: str,
    kind: HandoffKind,
    mode: HandoffMode,
    browser: BrowserName = None,
) -> str | list[ContentBlock]:
    async with _driving(config, browser) as driven:
        handed = await hand_over(driven, reason, kind, mode)
    return _said(BrowserTool.HANDOFF, driven, handed)


@tool(BrowserTool.CLOSE)
@with_doc(BROWSER_CLOSE)
async def browser_close(config: RunnableConfig, summary: str, browser: BrowserName = None) -> str:
    async with _driving(config, browser) as driven:
        ending = Ending(BrowserEnd.CLOSED, driven.secrets.redact(summary))
        await end_browser(driven.owner.key, ending, stream_sink())
    return BROWSER_CLOSED


tools = [
    browser_open,
    browser_python,
    browser_submit,
    browser_handoff,
    browser_close,
]
