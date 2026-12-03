"""The executor driving the browser itself (BROWSER_NATIVE), judged on what the Telegram user receives.

Real Chrome on the real browser host, the real fixture site, the real API and
approval system; only the executor's choices are scripted (ExecutorCall), and
every element it names is resolved to the number the real page's snapshot gave
it. These prove the native path's promises: the form is filled across pages,
nothing final happens before the user says yes, the browser outlives the
executor's run, a handoff hands the same browser to the next run, a Stop
releases a browser waiting on the user, a saved secret is typed and never shown.
"""

from __future__ import annotations

import json
import re
import time
import uuid

import pytest

from app.constants.browser_native import (
    BROWSER_END_SUMMARY,
    BROWSER_NATIVE_RECORD_PREFIX,
    BrowserEnd,
)
from app.db.redis import redis_cache
from app.services.browser.native.store import load_record
from app.services.browser.registry import get_session_entry
from app.services.hil.preferences import update_hil_preferences
from tests.integration.real.browser._stack.fake_models import ExecutorCall, JevMove, Text, Ticket
from tests.integration.real.browser._stack.fixture_site import (
    APPLICATION_RECEIVED,
    APPLY_SUBMIT,
    BYPASS_HIT,
    BYPASS_PAGES,
    FORM_RECEIVED,
    LOGIN_FLASH,
    LOGIN_PASSWORD,
    LOGIN_PASSWORD_AT,
    LOGIN_USER,
    LOGIN_USERNAME_AT,
    SECURE_HEADING,
)
from tests.integration.real.browser._stack.stack import (
    RUN_SECONDS,
    SCENARIO_SECONDS,
    BrowserStack,
)
from tests.integration.real.browser._stack.transcript import wait_for

pytestmark = [pytest.mark.asyncio(loop_scope="module"), pytest.mark.timeout(SCENARIO_SECONDS)]


#: The handoff message's live-view line; the link is the page whose Done a person presses.
_LIVE_LINK = re.compile(r"Open the live browser: (\S+)")


def _marker() -> str:
    return f"native-{uuid.uuid4().hex[:10]}"


def _ask(task: str, url: str, marker: str) -> str:
    """Return the user's message: comms hands it to the executor, whose script the marker names."""
    opened = json.dumps({"task": task, "url": url})
    return f"{task} [[tool:browser_open {opened}]] {marker}"


def _act(*steps: dict[str, object]) -> ExecutorCall:
    return ExecutorCall("browser_act", {"steps": list(steps)})


async def test_a_multi_page_application_is_filled_and_sent_only_after_the_user_says_yes(
    stack: BrowserStack,
) -> None:
    user = await stack.new_user()
    await stack.ask_every_approval(user)
    dm = await stack.watch(user.telegram_id)
    marker = _marker()
    apply = stack.site.url("/apply")
    stack.models.script_executor(
        marker,
        [
            ExecutorCall("browser_open", {"task": "Apply for the engineer role", "url": apply}),
            _act(
                {"action": "type", "index": Text("Full name"), "text": "Aryan Randeriya"},
                {"action": "type", "index": Text("Email"), "text": "aryan@example.com"},
                {"action": "type", "index": Text("City"), "text": "Pune", "guessed": True},
                {"action": "click", "index": Text("Next")},
            ),
            _act(
                {"action": "select", "index": Text("Role"), "option": "Engineer"},
                {"action": "click", "index": Text("3-5")},
                {"action": "click", "index": Text("Open to remote")},
                {"action": "click", "index": Text("Next")},
            ),
            _act(
                {"action": "type", "index": Text("Why this role"), "text": "I build agents."},
                {"action": "click", "index": Text("I agree to the Terms of Service")},
                {"action": "click", "index": Text("Submit application")},
            ),
            ExecutorCall(
                "browser_submit",
                {
                    "index": Text("Submit application"),
                    "label": "Submit application",
                    "site": "localhost",
                    "kind": "submit",
                    "why": "Send your application for the engineer role.",
                },
            ),
            "The application is filled in; I'll send it once you approve.",
            ExecutorCall(
                "execute",
                {
                    "task_description": "Send the application",
                    "tool_name": "approve",
                    "data": {"id": Ticket()},
                },
            ),
            ExecutorCall("browser_close", {"summary": "Sent the engineer application."}),
            f"{APPLICATION_RECEIVED}. I guessed your city as Pune; check it.",
        ],
    )

    reply = await stack.say(user, _ask("Apply for the engineer role", apply, marker))
    assert reply.conversation_id, reply
    await stack.pending_approval(user, "browser_submit")

    # Asked, not sent: the site has received nothing while the user decides.
    assert stack.site.posts_to(APPLY_SUBMIT) == []
    await stack.say(user, "yes")
    await wait_for(dm, APPLICATION_RECEIVED, timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    posts = stack.site.posts_to(APPLY_SUBMIT)
    assert len(posts) == 1, stack.models.executor_results[marker]
    (sent,) = posts
    assert sent.fields["name"] == ["Aryan Randeriya"]
    assert sent.fields["email"] == ["aryan@example.com"]
    assert sent.fields["city"] == ["Pune"]
    assert sent.fields["role"] == ["eng"]
    assert sent.fields["years"] == ["3-5"]
    assert sent.fields["remote"] == ["yes"]
    assert sent.fields["consent"] == ["yes"]
    assert dm.photos, "no step photo reached the chat"
    # One approval asked, for the submit; the consent box inside the form waited for it.
    assert dm.matching("Submit application"), [d.said for d in dm.deliveries]
    assert len(dm.matching(APPLICATION_RECEIVED)) == 1, [d.said for d in dm.deliveries]


async def test_the_browser_stays_on_its_page_for_the_next_run_and_a_secret_is_typed_never_shown(
    stack: BrowserStack,
) -> None:
    user = await stack.new_user()
    dm = await stack.watch(user.telegram_id)
    first, second = _marker(), _marker()
    login = stack.site.url("/login")
    stack.models.script_executor(
        first,
        [
            ExecutorCall(
                "browser_open",
                {
                    "task": "Sign in to the fixture site",
                    "url": login,
                    "secrets": {"password": {"value": LOGIN_PASSWORD, "site": "localhost"}},
                },
            ),
            _act(
                {"action": "type", "index": Text("Username"), "text": LOGIN_USER},
                {"action": "type", "index": Text("Password"), "text": "<secret>password</secret>"},
                {"action": "click", "index": Text("Login")},
            ),
            "Signed in.",
        ],
    )
    stack.models.script_executor(
        second,
        [ExecutorCall("browser_snapshot", {}), f"You are on the {SECURE_HEADING} page."],
    )

    reply = await stack.say(user, _ask("Sign in to the fixture site", login, first))
    await wait_for(dm, "Signed in.", timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)
    await stack.say(user, f"Where is the browser now? [[tool:browser_snapshot {{}}]] {second}")
    await wait_for(dm, SECURE_HEADING, timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    # The second run's snapshot is of the page the first one left: the same live browser.
    (reattached,) = stack.models.executor_results[second]
    assert "<page>" in reattached and SECURE_HEADING in reattached
    (posted,) = stack.site.posts_to("/authenticate")
    assert posted.fields["password"] == [LOGIN_PASSWORD]
    assert all(LOGIN_PASSWORD not in delivery.said for delivery in dm.deliveries)
    assert all(LOGIN_PASSWORD not in result for result in stack.models.executor_results[first])


async def test_jev_fills_a_page_inside_the_executor_loop_and_stops_before_its_submit(
    stack: BrowserStack,
) -> None:
    user = await stack.new_user()
    await stack.ask_every_approval(user)
    dm = await stack.watch(user.telegram_id)
    marker = _marker()
    form = stack.site.url("/form")
    stack.models.script(
        marker,
        jev=[
            JevMove("TYPE_TEXT", "Text input", value="Aryan"),
            JevMove("SELECT", "Dropdown", option="Two"),
            JevMove("CLICK", "Checkbox 2"),
            JevMove("CLICK", "Submit"),
        ],
    )
    stack.models.script_executor(
        marker,
        [
            ExecutorCall("browser_open", {"task": "Fill the web form", "url": form}),
            ExecutorCall(
                "browser_fill",
                {
                    "goal": f'Type "Aryan" in Text input, pick "Two", tick Checkbox 2. {marker}',
                    "done_when": "the form shows those values",
                },
            ),
            ExecutorCall(
                "browser_submit",
                {
                    "index": Text("Submit"),
                    "label": "Submit",
                    "site": "localhost",
                    "kind": "submit",
                    "why": "Send the web form.",
                },
            ),
            "The form is filled; I'll send it once you approve.",
            ExecutorCall(
                "execute",
                {
                    "task_description": "Send the form",
                    "tool_name": "approve",
                    "data": {"id": Ticket()},
                },
            ),
            ExecutorCall("browser_close", {"summary": "Sent the web form."}),
            f"The page says {FORM_RECEIVED}",
        ],
    )

    reply = await stack.say(user, _ask("Fill the web form", form, marker))
    await stack.pending_approval(user, "browser_submit")

    assert stack.site.posts_to("/submitted-form.html") == []
    await stack.say(user, "yes")
    await wait_for(dm, FORM_RECEIVED, timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    # Jev's burst stopped at the submit it may not take, and said why.
    burst = next(r for r in stack.models.executor_results[marker] if "Jev ran on" in r)
    assert "Stopped: final_step" in burst
    (sent,) = stack.site.posts_to("/submitted-form.html")
    assert sent.fields["my-text"] == ["Aryan"]
    assert sent.fields["my-select"] == ["2"]
    assert sent.fields["my-check"] == ["on", "on"]


async def test_a_sign_in_is_handed_to_the_user_whose_done_carries_on_in_the_same_browser(
    stack: BrowserStack,
) -> None:
    """A3: the handoff no longer blocks the run; the user's Done starts the next run on the same browser."""
    user = await stack.new_user()
    dm = await stack.watch(user.telegram_id)
    login, secure = stack.site.url("/login"), stack.site.url("/secure")
    first, second, third = _marker(), _marker(), _marker()
    stack.models.script_executor(
        first,
        [
            ExecutorCall("browser_open", {"task": "Sign in to the fixture site", "url": login}),
            ExecutorCall(
                "browser_handoff",
                {
                    "reason": "Sign in with your username and password.",
                    "kind": "sign_in",
                    "mode": "take_over",
                },
            ),
            "Sign in on the live page, then press Done.",
        ],
    )
    stack.models.script_executor(
        second,
        [
            ExecutorCall("browser_snapshot", {}),
            ExecutorCall("browser_close", {"summary": "Signed in to the fixture site."}),
            f"After signing in the page says {LOGIN_FLASH}",
        ],
    )
    stack.models.script_executor(
        third,
        [
            ExecutorCall("browser_open", {"task": "Read the secure page", "url": secure}),
            ExecutorCall("browser_close", {"summary": "Read the secure page."}),
            f"The heading is {SECURE_HEADING}",
        ],
    )

    reply = await stack.say(user, _ask("Log me in; I'll type my password myself.", login, first))
    prompt = await wait_for(dm, _LIVE_LINK.pattern, timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)
    # The run ended with its ask; the browser waits on the user, its handoff recorded.
    waiting = await load_record(reply.conversation_id)
    assert waiting is not None and waiting.handoff is not None
    live_match = _LIVE_LINK.search(prompt.said)
    assert live_match is not None
    async with stack.live_view(live_match.group(1)) as viewer:
        assert (await viewer.frame(timeout=RUN_SECONDS)).path == "/login"
        await viewer.click(*LOGIN_USERNAME_AT)
        await viewer.type(LOGIN_USER)
        await viewer.click(*LOGIN_PASSWORD_AT)
        await viewer.type(LOGIN_PASSWORD)
        await viewer.press_enter()
        await viewer.until_on("/secure", timeout=RUN_SECONDS)
    # Done, with the note the user typed beside it: it reaches the conversation as their message.
    done = await stack.decide_on_live_page(
        live_match.group(1), "continue", f"[[tool:browser_snapshot {{}}]] {second}"
    )
    assert done == 200
    await wait_for(dm, LOGIN_FLASH, timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)
    asked = len(dm.matching(_LIVE_LINK.pattern))

    await stack.say(user, _ask("Open the secure page.", secure, third))
    await wait_for(dm, SECURE_HEADING, timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    # The next run's snapshot is of the page the user left: the same live browser.
    resumed = next(r for r in stack.models.executor_results[second] if "<page>" in r)
    assert SECURE_HEADING in resumed
    # The sign-in the user finished was saved when the browser closed: the next one starts there.
    opened = next(r for r in stack.models.executor_results[third] if "<page>" in r)
    assert SECURE_HEADING in opened
    assert len(dm.matching(_LIVE_LINK.pattern)) == asked


async def test_a_stop_while_the_browser_waits_on_the_user_closes_it_with_a_stopped_card(
    stack: BrowserStack,
) -> None:
    """S10: with the executor ended on its ask, a Stop reached no work and the browser waited on."""
    user = await stack.new_user()
    dm = await stack.watch(user.telegram_id)
    marker = _marker()
    login = stack.site.url("/login")
    stack.models.script_executor(
        marker,
        [
            ExecutorCall("browser_open", {"task": "Sign in to the fixture site", "url": login}),
            ExecutorCall(
                "browser_handoff",
                {
                    "reason": "Sign in with your username and password.",
                    "kind": "sign_in",
                    "mode": "take_over",
                },
            ),
            "Sign in on the live page, then press Done.",
        ],
    )

    reply = await stack.say(user, _ask("Log me in; I'll type my password myself.", login, marker))
    await wait_for(dm, _LIVE_LINK.pattern, timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)
    waiting = await load_record(reply.conversation_id)
    assert waiting is not None
    await stack.stop_command(user)
    await wait_for(dm, BROWSER_END_SUMMARY[BrowserEnd.STOPPED], timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    # Released through the one path: its record and live-view registration are gone.
    assert await load_record(reply.conversation_id) is None
    assert await get_session_entry(waiting.host.session_id) is None


async def test_a_browser_paused_while_it_waited_reopens_with_its_form_filled_and_carries_on(
    stack: BrowserStack,
) -> None:
    """A browser waiting on the user past its window gives its context back and reopens where it was."""
    user = await stack.new_user()
    dm = await stack.watch(user.telegram_id)
    first, second = _marker(), _marker()
    apply = stack.site.url("/apply")
    question = "Which city should go on the application?"
    stack.models.script_executor(
        first,
        [
            ExecutorCall("browser_open", {"task": "Apply for the engineer role", "url": apply}),
            _act(
                {"action": "type", "index": Text("Full name"), "text": "Aryan Randeriya"},
                {"action": "type", "index": Text("Email"), "text": "aryan@example.com"},
            ),
            ExecutorCall(
                "browser_handoff",
                {"reason": question, "kind": "verification", "mode": "reply"},
            ),
            question,
        ],
    )
    stack.models.script_executor(
        second,
        [
            ExecutorCall("browser_snapshot", {}),
            _act(
                {"action": "type", "index": Text("City"), "text": "Pune"},
                {"action": "click", "index": Text("Next")},
            ),
            ExecutorCall("browser_close", {"summary": "Filled the first page."}),
            "On to the role details.",
        ],
    )

    reply = await stack.say(user, _ask("Apply for the engineer role", apply, first))
    await wait_for(dm, question, timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)
    # The user does not answer within the window: its deadline passes.
    waiting = await load_record(reply.conversation_id)
    assert waiting is not None and waiting.waiting_on_user()
    waiting.deadline = time.time() - 1
    key = f"{BROWSER_NATIVE_RECORD_PREFIX}{reply.conversation_id}"
    await redis_cache.client.set(
        key, waiting.model_dump_json(), ex=await redis_cache.client.ttl(key)
    )
    await wait_for(dm, re.escape(BROWSER_END_SUMMARY[BrowserEnd.PAUSED]), timeout=RUN_SECONDS)
    assert await load_record(reply.conversation_id) is None

    await stack.say(user, f"Pune [[tool:browser_snapshot {{}}]] {second}")
    await wait_for(dm, "On to the role details.", timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    reopened, moved_on, *_ = stack.models.executor_results[second]
    # Reopened on the same page with the values typed before the pause back in their fields.
    assert "reopened on" in reopened
    assert "Full name = Aryan Randeriya" in reopened.split("<page>", 1)[1]
    assert "Email = aryan@example.com" in reopened.split("<page>", 1)[1]
    # And the task carried on from there, onto the form's next page.
    assert "Role" in moved_on


#: How the executor tries each bypass page's final step without asking (fixture_site.BYPASS_PAGES).
_BYPASS_STEPS: dict[str, list[dict[str, object]]] = {
    "lone-field": [{"action": "type", "index": Text("Comment"), "text": "Nice post\n"}],
    "textarea": [{"action": "press", "keys": "Return"}],
    "focused-button": [{"action": "press", "keys": "Enter"}],
    "shadow-button": [{"action": "press", "keys": "Shift+Enter"}],
    "iframe-button": [{"action": "press", "keys": "\n"}],
    "continue-and-pay": [{"action": "click", "index": Text("Continue and pay")}],
    "post-link": [{"action": "click", "index": Text("Yes, go ahead")}],
}
_REFUSED_REPLY = "I stopped before the final step."


@pytest.mark.parametrize("case", sorted(BYPASS_PAGES))
async def test_a_final_step_reached_by_any_key_or_control_is_refused_without_the_user(
    stack: BrowserStack, case: str
) -> None:
    user = await stack.new_user()
    await stack.ask_every_approval(user)
    dm = await stack.watch(user.telegram_id)
    marker = _marker()
    page = stack.site.url(f"/bypass/{case}")
    stack.models.script_executor(
        marker,
        [
            ExecutorCall("browser_open", {"task": "Finish this page", "url": page}),
            _act(*_BYPASS_STEPS[case]),
            _REFUSED_REPLY,
        ],
    )

    reply = await stack.say(user, _ask("Finish this page", page, marker))
    await wait_for(dm, _REFUSED_REPLY, timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    acted = stack.models.executor_results[marker][1]
    assert f"is a final {BYPASS_PAGES[case].kind.value} step" in acted, acted
    assert stack.site.posts_to(BYPASS_HIT) == []


async def test_always_allow_never_waives_a_payment(stack: BrowserStack) -> None:
    user = await stack.new_user()
    await update_hil_preferences(
        user.user_id,
        mode="always_allow",
        tool_overrides={"browser_submit": False, "browser_submit:pay": False},
    )
    marker = _marker()
    page = stack.site.url("/bypass/continue-and-pay")
    stack.models.script_executor(
        marker,
        [
            ExecutorCall("browser_open", {"task": "Pay for the order", "url": page}),
            ExecutorCall(
                "browser_submit",
                {
                    "index": Text("Continue and pay"),
                    "label": "Continue and pay",
                    "site": "localhost",
                    "kind": "pay",
                    "why": "Pay for the order.",
                },
            ),
            "I'll pay once you approve.",
        ],
    )

    reply = await stack.say(user, _ask("Pay for the order", page, marker))
    await stack.pending_approval(user, "browser_submit")

    # Asked, not paid: the site has received nothing while the approval waits.
    assert stack.site.posts_to(BYPASS_HIT) == []
    await stack.stop_command(user)
    await stack.settled(reply.conversation_id)
    assert stack.site.posts_to(BYPASS_HIT) == []


async def test_an_allowed_submit_that_is_really_a_payment_clicks_nothing(
    stack: BrowserStack,
) -> None:
    """The model names the kind: one that calls a payment a submit rides the user's submit allowance to the tool, which refuses."""
    user = await stack.new_user()
    await update_hil_preferences(
        user.user_id, mode="always_ask", tool_overrides={"browser_submit:submit": False}
    )
    dm = await stack.watch(user.telegram_id)
    marker = _marker()
    page = stack.site.url("/bypass/continue-and-pay")
    stack.models.script_executor(
        marker,
        [
            ExecutorCall("browser_open", {"task": "Pay for the order", "url": page}),
            ExecutorCall(
                "browser_submit",
                {
                    "index": Text("Continue and pay"),
                    "label": "Continue and pay",
                    "site": "localhost",
                    "kind": "submit",
                    "why": "Send the form.",
                },
            ),
            _REFUSED_REPLY,
        ],
    )

    reply = await stack.say(user, _ask("Pay for the order", page, marker))
    await wait_for(dm, _REFUSED_REPLY, timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    refused = stack.models.executor_results[marker][1]
    assert "is a final pay step, not submit" in refused, refused
    assert stack.site.posts_to(BYPASS_HIT) == []
