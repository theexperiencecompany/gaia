"""The executor driving the browser itself (BROWSER_NATIVE), judged on what the Telegram user receives.

Real Chrome on the real browser host, the real fixture site, the real API and
approval system; only the executor's choices are scripted (ExecutorCall), and
every element it names is resolved to the number the real page's snapshot gave
it. These prove the native path's promises: the form is filled across pages,
nothing final happens before the user says yes, the browser outlives the
executor's run, a saved secret is typed and never shown.
"""

from __future__ import annotations

import json
import uuid

import pytest

from tests.integration.real.browser._stack.fake_models import ExecutorCall, JevMove, Text, Ticket
from tests.integration.real.browser._stack.fixture_site import (
    APPLICATION_RECEIVED,
    APPLY_SUBMIT,
    FORM_RECEIVED,
    LOGIN_PASSWORD,
    LOGIN_USER,
    SECURE_HEADING,
)
from tests.integration.real.browser._stack.stack import (
    RUN_SECONDS,
    SCENARIO_SECONDS,
    BrowserStack,
)
from tests.integration.real.browser._stack.transcript import wait_for

pytestmark = [pytest.mark.asyncio(loop_scope="module"), pytest.mark.timeout(SCENARIO_SECONDS)]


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
    await stack.set_native(user)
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
    await stack.set_native(user)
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
    (posted,) = stack.site.posts_to("/authenticate")
    assert posted.fields["password"] == [LOGIN_PASSWORD]
    assert all(LOGIN_PASSWORD not in delivery.said for delivery in dm.deliveries)


async def test_jev_fills_a_page_inside_the_executor_loop_and_stops_before_its_submit(
    stack: BrowserStack,
) -> None:
    user = await stack.new_user()
    await stack.set_native(user)
    await stack.ask_every_approval(user)
    dm = await stack.watch(user.telegram_id)
    marker = _marker()
    form = stack.site.url("/form")
    stack.models.script(
        marker,
        agent=[],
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
                {"index": Text("Submit"), "label": "Submit", "why": "Send the web form."},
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
