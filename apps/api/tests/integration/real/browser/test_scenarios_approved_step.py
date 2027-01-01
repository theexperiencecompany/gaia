"""The one step an approval is for is taken by the approval itself, as an email's is sent by it.

Found on the real model: an approval only unlocked the press, so a run that redeemed it and
ended told the user the form was sent. Here no scripted turn ever presses again.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import time

import pytest

from app.constants.browser import (
    BROWSER_END_SUMMARY,
    BROWSER_RECORD_PREFIX,
    BrowserEnd,
    BrowserTool,
)
from app.services.browser.store import BrowserRecord, load_record
from tests._harness.waits import until
from tests.integration.real.browser._stack.fake_models import ExecutorCall
from tests.integration.real.browser._stack.fixture_site import BYPASS_HIT, JOIN
from tests.integration.real.browser._stack.scenario import Play, approve, cell, click, fill, submit
from tests.integration.real.browser._stack.scenario_site import REDRAWN
from tests.integration.real.browser._stack.stack import RUN_SECONDS, SCENARIO_SECONDS, BrowserStack
from tests.integration.real.browser._stack.transcript import wait_for

pytestmark = [pytest.mark.asyncio(loop_scope="module"), pytest.mark.timeout(SCENARIO_SECONDS)]

_SUBMIT_FORM = json.dumps("document.querySelector('form').submit()")


@dataclass(frozen=True)
class _Stop:
    """A page, the cell that stops on its final step, and the post that step makes."""

    page: str
    lines: tuple[str, ...]
    posts_to: str
    fields: dict[str, list[str]]


_STOPS = {
    "a button": _Stop(
        JOIN,
        (fill("#username", "aryan"), click("#consent"), click("button[type=submit]")),
        JOIN,
        {"username": ["aryan"], "consent": ["yes"]},
    ),
    "a button drawn anew since": _Stop(
        REDRAWN,
        (fill("input[name=name]", "aryan"), click("button[type=submit]")),
        REDRAWN,
        {"name": ["aryan"]},
    ),
    "a button whose page asks are you sure": _Stop(
        "/close-account", (click("button"),), BYPASS_HIT, {"case": ["close-account"]}
    ),
    "Enter in a field": _Stop(
        "/bypass/lone-field",
        (click("input"), "press_key('Enter')"),
        BYPASS_HIT,
        {"case": ["lone-field"]},
    ),
    "page JavaScript": _Stop(
        "/signup",
        (fill("input[name=email]", "a@b.test"), f"js({_SUBMIT_FORM})"),
        "/signup",
        {"email": ["a@b.test"], "password": [""]},
    ),
}


async def _ask(play: Play, stack: BrowserStack, stop: _Stop) -> str:
    """Drive a run to the stop's approval and return its conversation; nothing was sent."""
    await stack.ask_every_approval(play.user)
    url = stack.site.url(stop.page)
    opened = {"goal": "Opened the page", "task": "Send the form", "url": url}
    reply = await play.ask(
        "Send this form",
        url,
        [
            ExecutorCall("browser_open", opened),
            cell("Filled it in", *stop.lines),
            submit("Sends the form."),
            "It is filled in. Send it?",
            approve("Send the form"),
            "All sent.",
        ],
    )
    await stack.pending_approval(play.user, BrowserTool.SUBMIT)
    await stack.settled(reply.conversation_id)
    assert stack.site.posts_to(stop.posts_to) == []
    return reply.conversation_id


@pytest.mark.parametrize("stop", _STOPS.values(), ids=_STOPS)
async def test_the_approval_takes_the_step_once_and_answers_with_the_page_after_it(
    play: Play, stack: BrowserStack, stop: _Stop
) -> None:
    conversation_id = await _ask(play, stack, stop)

    await play.answer("yes")
    await play.heard("All sent", conversation_id)

    assert stack.models.errors == []
    assert [post.fields for post in stack.site.posts_to(stop.posts_to)] == [stop.fields], (
        play.shown_to_executor(0)
    )
    assert len(await stack.approvals_asked(play.user)) == 1


async def test_an_approval_given_after_the_browser_paused_takes_the_step_on_the_reopened_page(
    play: Play, stack: BrowserStack
) -> None:
    stop = _STOPS["a button"]
    conversation_id = await _ask(play, stack, stop)

    async def asked_about() -> BrowserRecord | None:
        record = await load_record(conversation_id)
        return record if record is not None and record.waiting_on_user() else None

    waiting = await until(asked_about, "the browser waiting on the user", within=RUN_SECONDS)
    assert waiting is not None and stack.redis is not None
    waiting.deadline = time.time() - 1
    await stack.redis.set(
        f"{BROWSER_RECORD_PREFIX}{conversation_id}", waiting.model_dump_json(), keepttl=True
    )
    await wait_for(play.dm, BROWSER_END_SUMMARY[BrowserEnd.PAUSED], timeout=RUN_SECONDS)

    await play.answer("yes")
    await play.heard("All sent", conversation_id)

    assert stack.models.errors == []
    assert [post.fields for post in stack.site.posts_to(stop.posts_to)] == [stop.fields], (
        play.shown_to_executor(0)
    )
