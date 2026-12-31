"""The browser matrix's stops, judged on the real bot's Telegram chat: a run that ends on its own.

A site that is down or answers with a server error ends the run with one plain
message naming it, and nothing else is opened; a run that reaches its time cap
ends saying what it did and what it did not. This module's driven stack runs
the API with its browser run cap shortened to RUN_CAP_SECONDS.
"""

from __future__ import annotations

import re
import time

import pytest

from app.services.browser.paused import load_paused
from app.services.browser.store import load_record
from tests.integration.real.browser._stack.fake_models import ExecutorCall
from tests.integration.real.browser._stack.scenario import Play, cell, fill, scenario
from tests.integration.real.browser._stack.scenario_site import BROKEN, BROKEN_STATUS
from tests.integration.real.browser._stack.stack import (
    RUN_SECONDS,
    SCENARIO_SECONDS,
    BrowserStack,
)
from tests.integration.real.browser._stack.transcript import wait_for

pytestmark = [pytest.mark.asyncio(loop_scope="module"), pytest.mark.timeout(SCENARIO_SECONDS)]

#: The driven API's browser run cap (conftest's RUN_CAP_ATTRIBUTE): short, so a run reaches it.
RUN_CAP_SECONDS = 25
#: How soon the user hears their site is down, from their message.
_TOLD_WITHIN_SECONDS = 30
_NAME = "Aryan Randeriya"
_WAIT_SECONDS = 10
#: More waiting than the cap allows: the run is stopped partway through it.
_WAITS_PAST_THE_CAP = 6


async def _told_once(play: Play, stack: BrowserStack, conversation_id: str, said: str) -> str:
    """Return the one message matching said, once the conversation is quiet."""
    await stack.settled(conversation_id)
    told = play.dm.matching(said)
    assert len(told) == 1, play.said()
    return told[0].said


@scenario(
    "site that is down",
    "A site that refuses connections is told within 30 seconds in one plain message naming "
    "it and its error, and no other site is tried",
)
async def test_a_site_that_is_down_is_told_at_once_and_no_other_site_is_tried(
    play: Play, stack: BrowserStack
) -> None:
    """Regression: a Telegram run wandered 12 minutes, opening example.com, on a site that was down."""
    down = f"{stack.site.down}/orders"
    started = time.monotonic()
    reply = await play.ask(
        "Check my order status on",
        down,
        [
            ExecutorCall(
                "browser_open",
                {"goal": "Opened the page", "task": "Check the order status", "url": down},
            ),
            ExecutorCall(
                "browser_open",
                {
                    "goal": "Opened the page",
                    "task": "Find the status",
                    "url": "https://example.com",
                },
            ),
            "Your site is down, but example.com works.",
        ],
    )
    # A real model words the reply itself: what must reach the user is the host, at once.
    said = (
        "couldn't reach"
        if play.driven
        else f"{re.escape(down.split('/')[2])}|ERR_CONNECTION_REFUSED"
    )
    await wait_for(play.dm, said, timeout=_TOLD_WITHIN_SECONDS)
    told_after = time.monotonic() - started
    told = await _told_once(play, stack, reply.conversation_id, said)

    assert told_after <= _TOLD_WITHIN_SECONDS
    assert stack.models.errors == []
    assert down.split("/")[2] in told or "ERR_CONNECTION_REFUSED" in told, told
    assert not play.dm.matching("example.com works")
    if play.driven:
        assert "ERR_CONNECTION_REFUSED" in told, told
        assert stack.models.calls_for(play.markers[0], "executor") == 1
    assert await load_record(reply.conversation_id) is None


@scenario(
    "page that errors",
    "A page that answers with a server error is told in one plain sentence, with no error "
    "dump, and the browser is closed",
)
async def test_a_page_that_fails_is_told_plainly(play: Play, stack: BrowserStack) -> None:
    broken = stack.site.url(BROKEN)
    reply = await play.ask(
        "Check my order status on the fixture site:",
        broken,
        [
            ExecutorCall(
                "browser_open",
                {"goal": "Opened the page", "task": "Check the order status", "url": broken},
            ),
            "The site's page failed to load.",
        ],
    )
    said = "couldn't reach" if play.driven else str(BROKEN_STATUS)
    await wait_for(play.dm, said, timeout=_TOLD_WITHIN_SECONDS)
    told = await _told_once(play, stack, reply.conversation_id, said)

    assert stack.models.errors == []
    assert str(BROKEN_STATUS) in told, told
    said = play.said()
    assert "Traceback" not in said
    assert "Exception" not in said
    if play.driven:
        assert stack.models.calls_for(play.markers[0], "executor") == 1
    assert await load_record(reply.conversation_id) is None
    assert await stack.approvals_asked(play.user) == []


async def test_a_run_that_reaches_its_time_cap_ends_saying_what_was_and_was_not_done(
    play: Play, stack: BrowserStack
) -> None:
    if not play.driven:
        pytest.skip("the shortened run cap is the driven stack's")
    apply = stack.site.url("/apply")
    waits = [cell("Waiting for the page", f"wait({_WAIT_SECONDS})")] * _WAITS_PAST_THE_CAP
    reply = await play.ask(
        f"Apply for the engineer role as {_NAME}",
        apply,
        [
            ExecutorCall(
                "browser_open",
                {"goal": "Opened the page", "task": "Apply for the engineer role", "url": apply},
            ),
            cell("Filling in your name", fill("input[name=name]", _NAME)),
            *waits,
            "Still filling the form.",
        ],
    )
    await wait_for(play.dm, "I stopped after", timeout=RUN_SECONDS)
    told = await _told_once(play, stack, reply.conversation_id, "I stopped after")

    assert stack.models.errors == []
    assert "Apply for the engineer role is not finished" in told, told
    assert not play.dm.matching("Still filling the form")
    ran = stack.models.calls_for(play.markers[0], "executor")
    assert ran < len(waits) + 2, ran
    assert await load_record(reply.conversation_id) is None
    kept = await load_paused(reply.conversation_id)
    assert kept is not None and kept.url == apply
    assert _NAME in [field.value for field in kept.fields]
    assert len(await play.recaps_shown()) == 1, play.said()
