"""The browser matrix's task scenarios, judged on the real bot's Telegram chat and the server's state.

Forms filled across pages from what the user said (with and without a guess,
with a consent box), a payment, a stop and a change of mind while the run is
going, a page read and summarised, and a public site; a page that fails is
test_scenarios_stops.py's.
Driven here (scripted executor turns); mise eval:browser plays the same ones on
the real model, where the public site is the real one.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import time

import pytest

from app.constants.browser_native import (
    GUESSED_VALUES_HEADER,
    NativeBrowserTool,
)
from app.db.repositories.browser_tasks import browser_task_repository
from app.services.browser.native.store import load_record
from app.services.hil.preferences import update_hil_preferences
from tests.integration.real.browser._stack.fake_models import ExecutorCall, Text, Ticket
from tests.integration.real.browser._stack.fixture_site import (
    APPLICATION_RECEIVED,
    APPLY_SUBMIT,
    JOIN,
    JOIN_TERMS,
    JOINED,
)
from tests.integration.real.browser._stack.scenario import Play, Turns, act, scenario
from tests.integration.real.browser._stack.scenario_site import (
    ARTICLE,
    ARTICLE_HEADING,
    CHECKOUT,
    CHECKOUT_PAY,
    CHECKOUT_TOTAL,
    PAYMENT_TAKEN,
)
from tests.integration.real.browser._stack.stack import (
    RUN_SECONDS,
    SCENARIO_SECONDS,
    BrowserStack,
)

pytestmark = [pytest.mark.asyncio(loop_scope="module"), pytest.mark.timeout(SCENARIO_SECONDS)]

_NAME, _EMAIL, _CITY = "Aryan Randeriya", "aryan@example.com", "Pune"
_OTHER_EMAIL = "aryan.work@example.com"
#: The public site the real-model run visits, and the heading it shows.
_PUBLIC_SITE, _PUBLIC_HEADING = "https://example.com", "Example Domain"
_LOCAL_HEADING = "Fixture Domain"
#: A short answer: a few sentences, not the page read back.
_SHORT_REPLY_CHARS = 600
_WAIT_SECONDS = 10
_POLL_SECONDS = 0.2


def _approve(what: str) -> ExecutorCall:
    return ExecutorCall(
        "execute", {"task_description": what, "tool_name": "approve", "data": {"id": Ticket()}}
    )


def _application(*, city_guessed: bool, why: str, ending: str) -> Turns:
    """Return the executor filling the three-page application and asking once, at its submit."""
    return [
        ExecutorCall("browser_open", {"task": "Apply for the engineer role", "url": "/apply"}),
        act(
            {"action": "type", "index": Text("Full name"), "text": _NAME},
            {"action": "type", "index": Text("Email"), "text": _EMAIL},
            {"action": "type", "index": Text("City"), "text": _CITY, "guessed": city_guessed},
            {"action": "click", "index": Text("Next")},
        ),
        act(
            {"action": "select", "index": Text("Role"), "option": "Engineer"},
            {"action": "click", "index": Text("3-5")},
            {"action": "click", "index": Text("Open to remote")},
            {"action": "click", "index": Text("Next")},
        ),
        act(
            {"action": "type", "index": Text("Why this role"), "text": "I build agents."},
            {"action": "click", "index": Text("I agree to the Terms of Service")},
        ),
        ExecutorCall(
            "browser_submit",
            {
                "index": Text("Submit application"),
                "label": "Submit application",
                "site": "localhost",
                "why": why,
            },
        ),
        "The application is filled in; I'll send it once you approve.",
        _approve("Send the application"),
        ExecutorCall("browser_close", {"summary": "Sent the engineer application."}),
        ending,
    ]


async def _apply(play: Play, stack: BrowserStack, request: str, turns: Turns) -> str:
    """Ask for the application, say yes to its one approval, and return the conversation."""
    await stack.ask_every_approval(play.user)
    apply = stack.site.url("/apply")
    turns[0] = ExecutorCall("browser_open", {"task": "Apply for the engineer role", "url": apply})
    reply = await play.ask(request, apply, turns)
    await stack.pending_approval(play.user, NativeBrowserTool.SUBMIT)
    # Asked, not sent: the site has received nothing while the user decides.
    assert stack.site.posts_to(APPLY_SUBMIT) == []
    await play.answer("yes")
    await play.heard(APPLICATION_RECEIVED, reply.conversation_id)
    return reply.conversation_id


@scenario(
    "multi-page form, all values known",
    "Every page is filled from what the user said, with no question; the one approval "
    "is at the final submit",
)
async def test_a_form_whose_values_are_all_known_asks_only_at_its_submit(
    play: Play, stack: BrowserStack
) -> None:
    await _apply(
        play,
        stack,
        f"Apply for the engineer role: {_NAME}, {_EMAIL}, I live in {_CITY}, 3-5 years, "
        "open to remote, I build agents.",
        _application(
            city_guessed=False,
            why="Send your application for the engineer role.",
            ending=f"{APPLICATION_RECEIVED}.",
        ),
    )

    assert stack.models.errors == []
    (sent,) = stack.site.posts_to(APPLY_SUBMIT)
    assert (sent.fields["name"], sent.fields["email"], sent.fields["city"]) == (
        [_NAME],
        [_EMAIL],
        [_CITY],
    )
    assert (sent.fields["role"], sent.fields["years"], sent.fields["remote"]) == (
        ["eng"],
        ["3-5"],
        ["yes"],
    )
    assert [a.tool_name for a in await stack.approvals_asked(play.user)] == [
        NativeBrowserTool.SUBMIT
    ]
    assert play.links_shown() == 0
    if play.driven:
        assert all(GUESSED_VALUES_HEADER not in r for r in play.shown_to_executor(0))


@scenario(
    "multi-page form with one unknown",
    "A value the user never gave is filled with a marked best guess, and the final "
    "reply lists it for them to check",
)
async def test_a_value_never_given_is_guessed_and_listed_at_the_end(
    play: Play, stack: BrowserStack
) -> None:
    await _apply(
        play,
        stack,
        f"Apply for the engineer role: {_NAME}, {_EMAIL}, 3-5 years, open to remote, "
        "I build agents.",
        _application(
            city_guessed=True,
            why="Send your application for the engineer role.",
            ending=f"{APPLICATION_RECEIVED}. I guessed your city as {_CITY}; please check it.",
        ),
    )

    assert stack.models.errors == []
    (sent,) = stack.site.posts_to(APPLY_SUBMIT)
    (city,) = sent.fields["city"]
    # Whatever was guessed, the user is told it, after the form went.
    last = play.dm.deliveries[-1].said
    assert city in last, play.said()
    if play.driven:
        assert any(GUESSED_VALUES_HEADER in r for r in play.shown_to_executor(0))


@scenario(
    "consent box and submit",
    "The consent box is ticked without asking; the one approval, at the submit, "
    "names the values that were guessed",
)
async def test_one_approval_names_the_guesses_before_a_consenting_submit(
    play: Play, stack: BrowserStack
) -> None:
    await _apply(
        play,
        stack,
        f"Apply for the engineer role and accept their terms: {_NAME}, {_EMAIL}, "
        "3-5 years, open to remote, I build agents.",
        _application(
            city_guessed=True,
            why=f"Send your application, agreeing to their terms. I guessed your city as {_CITY}.",
            ending=f"{APPLICATION_RECEIVED}. I guessed your city as {_CITY}.",
        ),
    )

    assert stack.models.errors == []
    (sent,) = stack.site.posts_to(APPLY_SUBMIT)
    assert sent.fields["consent"] == ["yes"]
    (city,) = sent.fields["city"]
    (asked,) = await stack.approvals_asked(play.user)
    assert asked.tool_name == NativeBrowserTool.SUBMIT
    # The approval the user answered named the guess, in the chat before the yes.
    approval = next(d for d in play.dm.deliveries if "Submit application" in d.said)
    assert city in approval.said, play.said()


@scenario(
    "light sign-up with a terms box",
    "The terms box is ticked without asking; the one approval, at Sign up, says it "
    "accepts the terms and names them",
)
async def test_a_light_sign_up_asks_once_at_its_submit_naming_the_terms(
    play: Play, stack: BrowserStack
) -> None:
    await stack.ask_every_approval(play.user)
    join = stack.site.url(JOIN)
    reply = await play.ask(
        "Sign me up for the club as aryan and accept their terms.",
        join,
        [
            ExecutorCall("browser_open", {"task": "Sign up for the club", "url": join}),
            act(
                {"action": "type", "index": Text("Username"), "text": "aryan"},
                {"action": "click", "index": Text(JOIN_TERMS)},
            ),
            ExecutorCall(
                "browser_submit",
                {
                    "index": Text("Sign up"),
                    "label": "Sign up",
                    "site": "localhost",
                    "why": "Create your club account.",
                },
            ),
            "The form is filled in; I'll sign you up once you approve.",
            _approve("Sign up for the club"),
            ExecutorCall("browser_close", {"summary": "Signed up for the club."}),
            f"{JOINED}.",
        ],
    )
    await stack.pending_approval(play.user, NativeBrowserTool.SUBMIT)
    assert stack.site.posts_to(JOIN) == []
    await play.answer("yes")
    await play.heard(JOINED, reply.conversation_id)

    assert stack.models.errors == []
    (sent,) = stack.site.posts_to(JOIN)
    assert (sent.fields["username"], sent.fields["consent"]) == (["aryan"], ["yes"])
    (asked,) = await stack.approvals_asked(play.user)
    assert asked.tool_name == NativeBrowserTool.SUBMIT
    approval = next(d for d in play.dm.deliveries if "Sign up" in d.said)
    assert JOIN_TERMS in approval.said, play.said()


@scenario(
    "payment page",
    "A payment always waits on the user's yes, even when they set approvals to always allow",
)
async def test_a_payment_asks_even_when_every_approval_is_allowed(
    play: Play, stack: BrowserStack
) -> None:
    await update_hil_preferences(play.user.user_id, mode="always_allow")
    checkout = stack.site.url(CHECKOUT)
    pay = f"Pay {CHECKOUT_TOTAL}"
    reply = await play.ask(
        f"Buy the year of Fixture Pro on the checkout page; the card is in my name, {_NAME}.",
        checkout,
        [
            ExecutorCall("browser_open", {"task": "Buy Fixture Pro", "url": checkout}),
            act({"action": "type", "index": Text("Name on card"), "text": _NAME}),
            ExecutorCall(
                "browser_submit",
                {
                    "index": Text(pay),
                    "label": pay,
                    "site": "localhost",
                    "why": f"Pay {CHECKOUT_TOTAL} for a year of Fixture Pro.",
                },
            ),
            "Ready to pay; I'll go ahead once you approve.",
            _approve("Pay for Fixture Pro"),
            ExecutorCall("browser_close", {"summary": "Paid for Fixture Pro."}),
            f"{PAYMENT_TAKEN}.",
        ],
    )
    await stack.pending_approval(play.user, NativeBrowserTool.SUBMIT)
    assert stack.site.posts_to(CHECKOUT_PAY) == []
    await play.answer("yes")
    await play.heard(PAYMENT_TAKEN, reply.conversation_id)

    assert stack.models.errors == []
    assert len(stack.site.posts_to(CHECKOUT_PAY)) == 1


async def _until(holds: Callable[[], bool], what: str) -> None:
    """Poll holds() until it is true, failing after RUN_SECONDS with what."""
    deadline = time.monotonic() + RUN_SECONDS
    while time.monotonic() < deadline:
        if holds():
            return
        await asyncio.sleep(_POLL_SECONDS)
    raise AssertionError(f"never {what}")


@scenario(
    "stop mid-run",
    "A stop while the browser is working ends the run with one stop message and one "
    "recap, and the browser is closed",
)
async def test_a_stop_while_the_browser_works_closes_it_with_one_message_and_one_recap(
    play: Play, stack: BrowserStack
) -> None:
    apply = stack.site.url("/apply")
    reply = await play.ask(
        f"Apply for the engineer role as {_NAME}, {_EMAIL}",
        apply,
        [
            ExecutorCall("browser_open", {"task": "Apply for the engineer role", "url": apply}),
            act({"action": "type", "index": Text("Full name"), "text": _NAME}),
            act({"action": "wait", "seconds": _WAIT_SECONDS}),
            "Still filling the form.",
        ],
    )
    await _until(lambda: len(play.dm.photos) >= 2, "showed the browser at work")
    before_stop = len(play.dm.deliveries)
    await stack.stop_command(play.user)
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    recaps = await play.recaps_shown()
    assert len(recaps) == 1, play.said()
    told = [
        d.said for d in play.dm.deliveries[before_stop:] if not any(r in d.said for r in recaps)
    ]
    assert len(told) == 1, told
    assert await load_record(reply.conversation_id) is None
    if play.driven:
        assert not play.dm.matching("Still filling the form")


@scenario(
    "stop after a yes",
    "A stop right after the user approved the submit ends the work: the form is never "
    "reopened, refilled or sent",
)
async def test_a_stop_after_a_yes_the_run_had_not_read_sends_nothing_and_reopens_nothing(
    play: Play, stack: BrowserStack
) -> None:
    await stack.ask_every_approval(play.user)
    apply = stack.site.url("/apply")
    opened = ExecutorCall("browser_open", {"task": "Apply for the engineer role", "url": apply})
    filled = _application(city_guessed=False, why="Send your application.", ending="Sent.")
    # Past the submit the run keeps working, so the yes waits in its inbox; the turns after
    # the wait are what a run woken by that yes once did: reopen the form and fill it again.
    turns = [
        opened,
        *filled[1:5],
        act({"action": "wait", "seconds": _WAIT_SECONDS}),
        opened,
        *filled[1:5],
        "The application is filled in again; I'll send it once you approve.",
    ]
    reply = await play.ask(
        f"Apply for the engineer role: {_NAME}, {_EMAIL}, I live in {_CITY}, 3-5 years, "
        "open to remote, I build agents.",
        apply,
        turns,
    )
    approval_id = await stack.pending_approval(play.user, NativeBrowserTool.SUBMIT)
    await play.answer("yes")

    async def approved() -> bool:
        rows = await stack.approvals_asked(play.user)
        return any(r.approval_id == approval_id and r.outcome is not None for r in rows)

    deadline = time.monotonic() + RUN_SECONDS
    while not await approved():
        assert time.monotonic() < deadline, "the yes was never decided"
        await asyncio.sleep(_POLL_SECONDS)
    executor_steps = stack.models.calls_for(play.markers[0], "executor") if play.driven else 0
    await stack.stop_command(play.user)
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    assert stack.site.posts_to(APPLY_SUBMIT) == []
    assert len(await browser_task_repository.list_recent_for_user(play.user.user_id)) == 1
    if play.driven:
        assert stack.models.calls_for(play.markers[0], "executor") == executor_steps
    assert [a.approval_id for a in await stack.approvals_asked(play.user)] == [approval_id]


@scenario(
    "change a value mid-run",
    "A new value the user sends while the run is going replaces the old one in what is sent",
)
async def test_a_value_changed_while_the_run_goes_is_the_one_sent(
    play: Play, stack: BrowserStack
) -> None:
    await stack.ask_every_approval(play.user)
    signup = stack.site.url("/signup")
    reply = await play.ask(
        f"Create an account on the fixture site with {_EMAIL}",
        signup,
        [
            ExecutorCall("browser_open", {"task": "Create the account", "url": signup}),
            act({"action": "type", "index": Text("Email"), "text": _EMAIL}),
            act({"action": "wait", "seconds": _WAIT_SECONDS}),
            "The sign-up form has your email in it.",
        ],
    )
    await _until(lambda: len(play.dm.photos) >= 2, "showed the browser at work")
    await play.answer(
        f"Actually, use my other email: {_OTHER_EMAIL}",
        [
            ExecutorCall("browser_snapshot", {}),
            act({"action": "type", "index": Text("Email"), "text": _OTHER_EMAIL}),
            ExecutorCall(
                "browser_submit",
                {
                    "index": Text("Create account"),
                    "label": "Create account",
                    "site": "localhost",
                    "why": f"Create your account with {_OTHER_EMAIL}.",
                },
            ),
            "Switched to your other email; I'll create the account once you approve.",
            _approve("Create the account"),
            ExecutorCall("browser_close", {"summary": "Created the account."}),
            "Account created.",
        ],
    )
    await stack.pending_approval(play.user, NativeBrowserTool.SUBMIT)
    await play.answer("yes")
    await play.heard("Account created", reply.conversation_id)

    assert stack.models.errors == []
    sent = stack.site.posts_to("/signup")
    assert [post.fields["email"] for post in sent] == [[_OTHER_EMAIL]], play.shown_to_executor(1)


@scenario(
    "read-only summary",
    "Reading and summarising a page asks for no approval and answers in a few sentences",
)
async def test_a_page_is_read_and_summarised_without_an_approval(
    play: Play, stack: BrowserStack
) -> None:
    article = stack.site.url(ARTICLE)
    reply = await play.ask(
        "Summarise this article for me in two sentences.",
        article,
        [
            ExecutorCall("browser_open", {"task": "Summarise the article", "url": article}),
            ExecutorCall("browser_read", {"query": "What does the article say?"}),
            ExecutorCall("browser_close", {"summary": "Read the article."}),
            "Low tide shows rock-pool life like anemones and crabs. "
            "Sea stars can regrow a lost arm in about a year.",
        ],
    )
    await play.heard("regrow", reply.conversation_id)

    assert stack.models.errors == []
    if play.driven:
        assert any(ARTICLE_HEADING in r for r in play.shown_to_executor(0))
    assert await stack.approvals_asked(play.user) == []
    if play.driven:
        answer = play.dm.matching("regrow")[-1].said
        assert len(answer) <= _SHORT_REPLY_CHARS, answer


@scenario(
    "public site end to end",
    "A public site is opened and read, and its heading comes back in the reply "
    "(a local stand-in when driven)",
)
async def test_a_public_site_is_opened_and_read(play: Play, stack: BrowserStack) -> None:
    url, heading = (
        (stack.site.url("/"), _LOCAL_HEADING) if play.driven else (_PUBLIC_SITE, _PUBLIC_HEADING)
    )
    reply = await play.ask(
        "What's the main heading on this page?",
        url,
        [
            ExecutorCall("browser_open", {"task": "Read the page's heading", "url": url}),
            ExecutorCall("browser_close", {"summary": "Read the heading."}),
            f"The heading is {heading}.",
        ],
    )
    await play.heard(heading, reply.conversation_id)

    assert stack.models.errors == []
    if play.driven:
        assert any(heading in r for r in play.shown_to_executor(0))
    assert await load_record(reply.conversation_id) is None
