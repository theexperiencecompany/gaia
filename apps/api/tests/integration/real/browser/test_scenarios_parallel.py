"""Several forms at once: a subagent and a browser of its own for each, one review, then all sent.

Prod run fbc00d39 filled every form one after another in one browser, ran out of time
and lost the lot. Driven here with scripted executor and subagent turns.
"""

from __future__ import annotations

import uuid

import pytest

from app.constants.browser import BrowserTool
from app.services.browser.store import chat_records
from tests._harness.waits import until
from tests.integration.real.browser._stack.fake_models import (
    ExecutorCall,
    Refusal,
    Reported,
    Ticket,
)
from tests.integration.real.browser._stack.fixture_site import JOIN
from tests.integration.real.browser._stack.scenario import Play, cell, click, fill, to_next_page
from tests.integration.real.browser._stack.stack import (
    RUN_SECONDS,
    SCENARIO_SECONDS,
    BrowserStack,
)

pytestmark = [pytest.mark.asyncio(loop_scope="module"), pytest.mark.timeout(SCENARIO_SECONDS)]

_FORMS = {"Club A": "aryan", "Club B": "dhruv"}
#: The executor waits in its own browser while both subagents fill theirs.
_WAIT_SECONDS = (6, 7, 8)
_SEND = "button[type=submit]"


def _worker(stack: BrowserStack, browser: str, username: str) -> ExecutorCall:
    """Script a subagent that fills one form, stops at its button and reports; return the call that spawns it."""
    marker = f"worker-{uuid.uuid4().hex[:10]}"
    join = stack.site.url(JOIN)
    stack.models.script_executor(
        marker,
        [
            ExecutorCall(
                "browser_open",
                {"goal": "Opened it", "task": f"Join {browser}", "url": join, "browser": browser},
            ),
            cell(
                "Filling it in",
                fill("#username", username),
                click("#consent"),
                click(_SEND),
                browser=browser,
            ),
            ExecutorCall("finish_task", {"result": Reported(browser)}),
        ],
    )
    # Past the 40 characters its result is announced under, or the executor's turn reads as the subagent's.
    task = f"Fill the {browser} form, press its button so it stops there, and report back. {marker}"
    return ExecutorCall("spawn_subagent", {"task": task})


async def test_two_forms_are_filled_side_by_side_reviewed_together_and_both_sent(
    play: Play, stack: BrowserStack
) -> None:
    if not play.driven:
        pytest.skip("the subagents' turns are scripted")
    await stack.ask_every_approval(play.user)
    home = stack.site.url("/")
    spawns = [_worker(stack, browser, username) for browser, username in _FORMS.items()]
    submits = [
        ExecutorCall(
            "browser_submit",
            {"refusal_id": Refusal(browser), "why": f"Joins {browser}.", "browser": browser},
        )
        for browser in _FORMS
    ]
    sends = [
        turn
        for at, browser in enumerate(_FORMS)
        for turn in (
            ExecutorCall(
                "execute",
                {
                    "task_description": f"Join {browser}",
                    "tool_name": "approve",
                    "data": {"id": Ticket(at)},
                },
            ),
            cell(f"Joined {browser}", to_next_page(_SEND), browser=browser),
        )
    ]
    reply = await play.ask(
        "Fill both club forms",
        home,
        [
            ExecutorCall(
                "browser_open", {"goal": "Opened the list", "task": "Fill both forms", "url": home}
            ),
            *spawns,
            *[cell("Waiting for the forms", f"wait({seconds})") for seconds in _WAIT_SECONDS],
            *submits,
            "Both forms are filled in. Send them?",
            *sends,
            "Both sent.",
        ],
    )

    async def both_asked() -> bool:
        return len(await stack.approvals_asked(play.user)) == len(_FORMS)

    await until(both_asked, "one approval per form", within=RUN_SECONDS)
    # Filled side by side, each in its own browser; nothing left before the user's word.
    names = {record.name for record in (await chat_records(reply.conversation_id)).values()}
    assert names == {None, *_FORMS}
    assert stack.site.posts_to(JOIN) == []
    asked = [row.args for row in await stack.approvals_asked(play.user)]
    assert {
        str(args["browser"]): username
        for args, username in zip(asked, _FORMS.values(), strict=True)
    } == _FORMS
    assert all(
        username in str(args["filled_in"])
        for args, username in zip(asked, _FORMS.values(), strict=True)
    ), asked

    await play.answer("yes 1 and 2")
    await play.heard("Both sent", reply.conversation_id)

    assert stack.models.errors == []
    sent = [post.fields["username"] for post in stack.site.posts_to(JOIN)]
    assert sorted(sent) == sorted([name] for name in _FORMS.values())
    assert {row.tool_name for row in await stack.approvals_asked(play.user)} == {BrowserTool.SUBMIT}
