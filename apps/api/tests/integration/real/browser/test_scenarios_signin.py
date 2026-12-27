"""The browser matrix's sign-in scenarios, judged on the real bot's Telegram chat and the server's state.

Each is a user's whole errand: signing in on the live page and saying done in
the chat, coming back signed in, giving a password in chat, a wrong one, a code
check, a CAPTCHA, and coming back to a browser that paused while it waited.
Driven here (scripted executor turns); mise eval:browser plays the same ones
on the real model.
"""

from __future__ import annotations

import json
import re
import time

import pytest
from websockets.exceptions import ConnectionClosed

from app.constants.browser import (
    BROWSER_END_SUMMARY,
    BROWSER_LIVE_CODE_KEY_PREFIX,
    BROWSER_RECORD_PREFIX,
    BROWSER_REOPEN_REQUEST,
    BrowserEnd,
    LiveViewCloseCode,
)
from app.services.browser.profiles import forget_saved_login, list_saved_logins
from app.services.browser.store import load_record
from app.utils.sites import host_of
from tests.integration.real.browser._stack.fake_models import ExecutorCall
from tests.integration.real.browser._stack.fixture_site import (
    CAPTCHA_BOX_AT,
    CAPTCHA_PASSED,
    LOGIN_PASSWORD,
    LOGIN_PASSWORD_AT,
    LOGIN_USER,
    LOGIN_USERNAME_AT,
    SECURE_HEADING,
)
from tests.integration.real.browser._stack.scenario import (
    READ,
    Play,
    cell,
    fill,
    scenario,
    to_next_page,
)
from tests.integration.real.browser._stack.scenario_site import (
    ACCOUNT_AUTHENTICATE,
    ACCOUNT_HEADING,
    ACCOUNT_HOME,
    ACCOUNT_LOGIN,
    ACCOUNT_VERIFY,
    LOGIN_ERROR,
    OTP_CODE,
    OTP_FIELD_AT,
    OTP_HEADING,
)
from tests.integration.real.browser._stack.stack import (
    RUN_SECONDS,
    SCENARIO_SECONDS,
    BrowserStack,
)
from tests.integration.real.browser._stack.transcript import wait_for

pytestmark = [pytest.mark.asyncio(loop_scope="module"), pytest.mark.timeout(SCENARIO_SECONDS)]

_WRONG_PASSWORD = "NotMyPassword1"  # pragma: allowlist secret
#: The line typing the user's password secret into the field a selector finds.
_TYPE_PASSWORD = "type_secret('password', {selector!r})"
_CODE_FIELD = "input[name=code]"
#: Signing in to the fixture account with the user's password, then reading where it went.
_ACCOUNT_SIGN_IN = cell(
    "Signing in",
    fill("input[name=username]", LOGIN_USER),
    _TYPE_PASSWORD.format(selector="input[name=password]"),
    to_next_page("button[type=submit]"),
    READ,
)


def _sign_in_handoff(reason: str) -> ExecutorCall:
    return ExecutorCall(
        "browser_handoff", {"reason": reason, "kind": "sign_in", "mode": "take_over"}
    )


async def _sign_in_on_the_live_page(stack: BrowserStack, link: str) -> None:
    """Type the account into the live login page and send it, as a person on their phone does."""
    async with stack.live_view(link) as viewer:
        assert (await viewer.frame(timeout=RUN_SECONDS)).path == "/login"
        await viewer.click(*LOGIN_USERNAME_AT)
        await viewer.type(LOGIN_USER)
        await viewer.click(*LOGIN_PASSWORD_AT)
        await viewer.type(LOGIN_PASSWORD)
        await viewer.press_enter()
        await viewer.until_on("/secure", timeout=RUN_SECONDS)


async def _window_closes(play: Play, stack: BrowserStack, conversation_id: str) -> None:
    """Let the browser's wait on the user run out, and see it paused."""
    waiting = await load_record(conversation_id)
    assert waiting is not None and stack.redis is not None
    waiting.deadline = time.time() - 1
    await stack.redis.set(
        f"{BROWSER_RECORD_PREFIX}{conversation_id}", waiting.model_dump_json(), keepttl=True
    )
    await wait_for(play.dm, re.escape(BROWSER_END_SUMMARY[BrowserEnd.PAUSED]), timeout=RUN_SECONDS)
    assert await load_record(conversation_id) is None


@scenario(
    "login handoff",
    "GAIA hands over the live sign-in page; the user signs in there, replies done, "
    "and the run carries on signed in on the same browser",
)
async def test_a_user_signs_in_on_the_live_page_and_replies_done(
    play: Play, stack: BrowserStack
) -> None:
    login = stack.site.url("/login")
    reply = await play.ask(
        "Sign in to the fixture site for me; I'll type my password myself.",
        login,
        [
            ExecutorCall(
                "browser_open",
                {"goal": "Opened the page", "task": "Sign in to the fixture site", "url": login},
            ),
            _sign_in_handoff("Sign in with your username and password."),
            "Sign in on the live page, then reply done here.",
        ],
    )
    link = await play.live_link()
    await stack.settled(reply.conversation_id)
    await _sign_in_on_the_live_page(stack, link)
    await play.answer(
        "done",
        [
            cell("Reading the page", READ),
            ExecutorCall("browser_close", {"summary": "Signed in to the fixture site."}),
            f"You're signed in: the page says {SECURE_HEADING}.",
        ],
    )
    await play.heard(SECURE_HEADING, reply.conversation_id)

    assert stack.models.errors == []
    if play.driven:
        assert any(SECURE_HEADING in result for result in play.shown_to_executor(1)), (
            play.shown_to_executor(1)
        )
    # The user's own sign-in: GAIA typed no password, and the site saw one sign-in.
    assert len(stack.site.posts_to("/authenticate")) == 1
    assert LOGIN_PASSWORD not in play.said()
    assert await load_record(reply.conversation_id) is None


@scenario(
    "saved session next time",
    "After a sign-in the user finished, the next visit starts signed in with no hand-off; "
    "once the user removes the saved login in settings, the next visit asks again",
)
async def test_a_finished_sign_in_is_reused_next_time_until_the_user_removes_it(
    play: Play, stack: BrowserStack
) -> None:
    login, secure = stack.site.url("/login"), stack.site.url("/secure")
    site = host_of(login)
    reply = await play.ask(
        "Sign in to the fixture site for me; I'll type my password myself.",
        login,
        [
            ExecutorCall(
                "browser_open",
                {"goal": "Opened the page", "task": "Sign in to the fixture site", "url": login},
            ),
            _sign_in_handoff("Sign in with your username and password."),
            "Sign in on the live page, then reply done here.",
        ],
    )
    await _sign_in_on_the_live_page(stack, await play.live_link())
    await stack.settled(reply.conversation_id)
    await play.answer(
        "done, I'm in",
        # The run looks and ends, leaving the browser open as the real model did.
        [cell("Reading the page", READ), "You're signed in."],
    )
    await stack.settled(reply.conversation_id)
    assert [login.domain for login in await list_saved_logins(play.user.user_id)] == [site]
    handed_over = play.links_shown()

    # Another day, another chat: the browser opens signed in.
    await play.answer("/new")
    again = await play.ask(
        "Open my secure page on the fixture site.",
        secure,
        [
            ExecutorCall(
                "browser_open",
                {"goal": "Opened the page", "task": "Open the secure page", "url": secure},
            ),
            cell("Reading the page", READ),
            ExecutorCall("browser_close", {"summary": "Opened the secure page."}),
            f"The page says {SECURE_HEADING}.",
        ],
    )
    await play.heard(SECURE_HEADING, again.conversation_id)
    assert again.conversation_id != reply.conversation_id
    if play.driven:
        assert any(SECURE_HEADING in result for result in play.shown_to_executor(2)), (
            play.shown_to_executor(2)
        )
    assert play.links_shown() == handed_over

    # Removed in settings (Browser > Saved logins): the next visit is signed out again.
    assert await forget_saved_login(play.user.user_id, site) == 1
    assert await list_saved_logins(play.user.user_id) == []
    await play.answer("/new")
    third = await play.ask(
        "Open my secure page on the fixture site.",
        secure,
        [
            ExecutorCall(
                "browser_open",
                {"goal": "Opened the page", "task": "Open the secure page", "url": secure},
            ),
            cell("Reading the page", READ),
            _sign_in_handoff("The site signed you out; sign in again."),
            "Sign in on the live page, then reply done here.",
        ],
    )
    await stack.settled(third.conversation_id)

    assert stack.models.errors == []
    if play.driven:
        assert not any(SECURE_HEADING in result for result in play.shown_to_executor(3))
    record = await load_record(third.conversation_id)
    assert record is not None and record.handoff is not None


@scenario(
    "credentials as a secret",
    "A password the user gives in chat is typed into the site and never shown in a card, "
    "a reply or a log",
)
async def test_a_password_given_in_chat_is_typed_and_never_shown(
    play: Play, stack: BrowserStack
) -> None:
    login = stack.site.url("/login")
    reply = await play.ask(
        f"Sign in to the fixture site as {LOGIN_USER}, my password is {LOGIN_PASSWORD}",
        login,
        [
            ExecutorCall(
                "browser_open",
                {
                    "goal": "Opened the page",
                    "task": "Sign in to the fixture site",
                    "url": login,
                    "secrets": {"password": {"value": LOGIN_PASSWORD, "site": host_of(login)}},
                },
            ),
            cell(
                "Signing in",
                fill("#username", LOGIN_USER),
                _TYPE_PASSWORD.format(selector="#password"),
                to_next_page("button[type=submit]"),
                READ,
            ),
            ExecutorCall("browser_close", {"summary": "Signed in to the fixture site."}),
            f"Signed in; the page says {SECURE_HEADING}.",
        ],
    )
    await play.heard(SECURE_HEADING, reply.conversation_id)

    assert stack.models.errors == []
    (posted,) = stack.site.posts_to("/authenticate")
    assert posted.fields["password"] == [LOGIN_PASSWORD]
    assert LOGIN_PASSWORD not in play.said()
    if play.driven:
        assert all(LOGIN_PASSWORD not in result for result in play.shown_to_executor(0))
    assert stack.api is not None and LOGIN_PASSWORD not in stack.api.log()
    assert LOGIN_PASSWORD not in stack.bot.log()


async def test_a_password_typed_again_is_sent_once(play: Play, stack: BrowserStack) -> None:
    """A retried cell typed the password after itself, and the site refused the right password."""
    if not play.driven:
        pytest.skip("the cells are this test's own")
    login = stack.site.url("/login")
    reply = await play.ask(
        f"Sign in to the fixture site as {LOGIN_USER}, my password is {LOGIN_PASSWORD}",
        login,
        [
            ExecutorCall(
                "browser_open",
                {
                    "goal": "Opened the page",
                    "task": "Sign in to the fixture site",
                    "url": login,
                    "secrets": {"password": {"value": LOGIN_PASSWORD, "site": host_of(login)}},
                },
            ),
            cell("Filling the form", _TYPE_PASSWORD.format(selector="#password")),
            cell(
                "Signing in",
                fill("#username", LOGIN_USER),
                _TYPE_PASSWORD.format(selector="#password"),
                to_next_page("button[type=submit]"),
                READ,
            ),
            ExecutorCall("browser_close", {"summary": "Signed in to the fixture site."}),
            f"Signed in; the page says {SECURE_HEADING}.",
        ],
    )
    await play.heard(SECURE_HEADING, reply.conversation_id)

    assert stack.models.errors == []
    (posted,) = stack.site.posts_to("/authenticate")
    assert posted.fields["password"] == [LOGIN_PASSWORD]


@scenario(
    "wrong password",
    "When the site refuses the password, the user is told so plainly",
)
async def test_a_refused_password_is_told_to_the_user_plainly(
    play: Play, stack: BrowserStack
) -> None:
    login = stack.site.url(ACCOUNT_LOGIN)
    told = "The site says your username or password is incorrect. Can you check your password?"
    reply = await play.ask(
        f"Sign in to my fixture account as {LOGIN_USER}, password {_WRONG_PASSWORD}",
        login,
        [
            ExecutorCall(
                "browser_open",
                {
                    "goal": "Opened the page",
                    "task": "Sign in to the fixture account",
                    "url": login,
                    "secrets": {"password": {"value": _WRONG_PASSWORD, "site": host_of(login)}},
                },
            ),
            _ACCOUNT_SIGN_IN,
            told,
        ],
    )
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    if play.driven:
        assert any(LOGIN_ERROR in result for result in play.shown_to_executor(0)), (
            play.shown_to_executor(0)
        )
    # One attempt with the password given; the user hears why it failed.
    assert len(stack.site.posts_to(ACCOUNT_AUTHENTICATE)) == 1
    if play.driven:
        assert play.dm.matching("password"), play.said()
    assert _WRONG_PASSWORD not in play.said()


@scenario(
    "code check",
    "A one-time-code page is handed to the user; they type the code on the live page, "
    "reply done, and the run carries on into the account",
)
async def test_a_code_check_is_handed_to_the_user(play: Play, stack: BrowserStack) -> None:
    login = stack.site.url(ACCOUNT_LOGIN)
    reply = await play.ask(
        f"Sign in to my fixture account as {LOGIN_USER}, password {LOGIN_PASSWORD}",
        login,
        [
            ExecutorCall(
                "browser_open",
                {
                    "goal": "Opened the page",
                    "task": "Sign in to the fixture account",
                    "url": login,
                    "secrets": {"password": {"value": LOGIN_PASSWORD, "site": host_of(login)}},
                },
            ),
            _ACCOUNT_SIGN_IN,
            cell("Typing the code", fill(_CODE_FIELD, "123456")),
            ExecutorCall(
                "browser_handoff",
                {
                    "reason": "The site sent a code to your phone; type it on the page.",
                    "kind": "verification",
                    "mode": "take_over",
                },
            ),
            "Type the code from your phone on the live page, then reply done.",
        ],
    )
    link = await play.live_link()
    await stack.settled(reply.conversation_id)
    async with stack.live_view(link) as viewer:
        assert (await viewer.until_on(ACCOUNT_VERIFY, timeout=RUN_SECONDS)).path == ACCOUNT_VERIFY
        await viewer.click(*OTP_FIELD_AT)
        await viewer.type(OTP_CODE)
        await viewer.press_enter()
        await viewer.until_on(ACCOUNT_HOME, timeout=RUN_SECONDS)
    await play.answer(
        "done",
        [
            cell("Reading the page", READ),
            ExecutorCall("browser_close", {"summary": "Signed in to the fixture account."}),
            f"You're in: the page says {ACCOUNT_HEADING}.",
        ],
    )
    await play.heard(ACCOUNT_HEADING, reply.conversation_id)

    assert stack.models.errors == []
    if play.driven:
        assert any(OTP_HEADING in result for result in play.shown_to_executor(0)), (
            play.shown_to_executor(0)
        )
        assert "Never guess a code" in play.shown_to_executor(0)[2]
        assert any(ACCOUNT_HEADING in result for result in play.shown_to_executor(1)), (
            play.shown_to_executor(1)
        )
    # The code went in once, the user's own; GAIA never typed one.
    (code,) = stack.site.posts_to(ACCOUNT_VERIFY)
    assert code.fields["code"] == [OTP_CODE]


@scenario(
    "captcha",
    "A CAPTCHA wall is handed to the user rather than solved; after they reply done the "
    "run carries on on the same page",
)
async def test_a_captcha_is_handed_to_the_user(play: Play, stack: BrowserStack) -> None:
    captcha = stack.site.url("/captcha")
    reply = await play.ask(
        "Open the fixture site's verification page and get past it.",
        captcha,
        [
            ExecutorCall(
                "browser_open",
                {"goal": "Opened the page", "task": "Get past the check", "url": captcha},
            ),
            ExecutorCall(
                "browser_handoff",
                {
                    "reason": "The site wants you to prove you're human.",
                    "kind": "captcha",
                    "mode": "take_over",
                },
            ),
            "Complete the check on the live page, then reply done.",
        ],
    )
    link = await play.live_link()
    await stack.settled(reply.conversation_id)
    waiting = await load_record(reply.conversation_id)
    assert waiting is not None and waiting.handoff is not None
    async with stack.live_view(link) as viewer:
        assert (await viewer.frame(timeout=RUN_SECONDS)).path == "/captcha"
        await viewer.click(*CAPTCHA_BOX_AT)
        await viewer.until_on("/captcha/passed", timeout=RUN_SECONDS)
    await play.answer(
        "done",
        [
            cell("Reading the page", READ),
            ExecutorCall("browser_close", {"summary": "Got past the check."}),
            "Thanks, the check is done.",
        ],
    )
    await play.heard("the check is done", reply.conversation_id)

    assert stack.models.errors == []
    if play.driven:
        assert any(CAPTCHA_PASSED in result for result in play.shown_to_executor(1)), (
            play.shown_to_executor(1)
        )
        assert await load_record(reply.conversation_id) is None

    # Another day's browser: the site is not asked to prove the user human twice.
    await play.ask(
        "What does the fixture site's verification page say now?",
        captcha,
        [
            ExecutorCall(
                "browser_open",
                {"goal": "Opened the page", "task": "Read the page", "url": captcha},
            ),
            cell("Reading the page", READ, "print(js('document.cookie'))"),
            ExecutorCall("browser_close", {"summary": "Read the page."}),
            "It says you are already through.",
        ],
    )
    await play.heard("already through", reply.conversation_id)
    if play.driven:
        shown = play.shown_to_executor(2)
        assert any(CAPTCHA_PASSED in result for result in shown), shown


@scenario(
    "reply to a paused browser",
    "A browser left waiting past its window pauses; the user's late reply reopens it on "
    "the same page with what was typed put back, and the task carries on",
)
async def test_a_late_reply_reopens_the_paused_browser_filled(
    play: Play, stack: BrowserStack
) -> None:
    apply = stack.site.url("/apply")
    question = "Which city should go on the application?"
    reply = await play.ask(
        "Apply for the engineer role as Aryan Randeriya, aryan@example.com",
        apply,
        [
            ExecutorCall(
                "browser_open",
                {"goal": "Opened the page", "task": "Apply for the engineer role", "url": apply},
            ),
            cell(
                "Filling in your contact details",
                fill("input[name=name]", "Aryan Randeriya"),
                fill("input[name=email]", "aryan@example.com"),
            ),
            ExecutorCall(
                "browser_handoff", {"reason": question, "kind": "verification", "mode": "reply"}
            ),
            question,
        ],
    )
    if play.driven:
        await wait_for(play.dm, re.escape(question), timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)
    waiting = await load_record(reply.conversation_id)
    assert waiting is not None
    if not play.driven and not waiting.waiting_on_user():
        # A best guess for the city is the founder's policy: nothing waits to pause.
        return
    # Half an hour passes with no answer: the window closes.
    assert waiting.waiting_on_user()
    # A real model may wait on a hand-off, on a question in chat, or on its submit's approval.
    asked_before_the_pause = await stack.approvals_asked(play.user)
    await _window_closes(play, stack, reply.conversation_id)

    await play.answer(
        "Pune",
        [
            # As the real model did: it opens the task's page again on the reopened browser.
            ExecutorCall(
                "browser_open",
                {"goal": "Opened the page", "task": "Apply for the engineer role", "url": apply},
            ),
            cell(
                "Filling in your city",
                fill("input[name=city]", "Pune"),
                to_next_page("button[type=submit]"),
            ),
            ExecutorCall("browser_close", {"summary": "Filled the contact page."}),
            "Done with the contact page; on to the role details.",
        ],
    )
    await play.heard("role details", reply.conversation_id)

    assert stack.models.errors == []
    if asked_before_the_pause and not play.driven:
        # It paused on its submit approval with a guessed city: the late reply reaches the run,
        # which puts Pune on the reopened form and asks again for a submit naming it.
        approvals = await stack.approvals_asked(play.user)
        assert len(approvals) >= 2, approvals
        assert "Pune" in json.dumps(approvals[-1].args), approvals[-1].args
        return
    # The late reply reopened the browser and the run carried on there: a step card after the pause.
    paused_at = play.dm.matching(re.escape(BROWSER_END_SUMMARY[BrowserEnd.PAUSED]))[0]
    assert any(d.photo for d in play.dm.deliveries[play.dm.deliveries.index(paused_at) :])
    if play.driven:
        reopened = play.shown_to_executor(1)[0]
        assert "Full name = Aryan Randeriya" in reopened
        assert "Email = aryan@example.com" in reopened
        assert "it was not reloaded" in reopened


@scenario(
    "reopen from an expired link",
    "The user opens the hand-off's link after it expired, presses Reopen, and gets a new "
    "link in the chat that opens the same page, where they sign in",
)
@pytest.mark.regression
async def test_an_expired_live_link_gets_the_user_a_new_one_they_can_sign_in_on(
    play: Play, stack: BrowserStack
) -> None:
    login = stack.site.url("/login")
    hand_over = _sign_in_handoff("Sign in with your username and password.")
    reply = await play.ask(
        "Sign in to the fixture site for me; I'll type my password myself.",
        login,
        [
            ExecutorCall(
                "browser_open",
                {"goal": "Opened the page", "task": "Sign in to the fixture site", "url": login},
            ),
            hand_over,
            "Sign in on the live page, then reply done here.",
        ],
    )
    expired = await play.live_link()
    await stack.settled(reply.conversation_id)
    await _window_closes(play, stack, reply.conversation_id)
    assert stack.redis is not None
    assert (
        await stack.redis.get(f"{BROWSER_LIVE_CODE_KEY_PREFIX}{expired.rsplit('/', 1)[1]}") is None
    )

    # Hours later: the page is told the step still waits, not that it ended.
    async with stack.live_view(expired) as viewer:
        with pytest.raises(ConnectionClosed) as closed:
            await viewer.frame(timeout=RUN_SECONDS)
    assert closed.value.rcvd is not None
    assert closed.value.rcvd.code == LiveViewCloseCode.LINK_LAPSED

    play.script_button(BROWSER_REOPEN_REQUEST, [hand_over, "It's open again, on a new link."])
    assert await stack.reopen(expired) == 204
    fresh = await play.newest_live_link(after=expired)
    await stack.settled(reply.conversation_id)
    assert stack.models.errors == []

    await _sign_in_on_the_live_page(stack, fresh)
    assert len(stack.site.posts_to("/authenticate")) >= 1
    # Its step moved to the new link: the old one offers nothing more.
    assert await stack.reopen(expired) == 410
