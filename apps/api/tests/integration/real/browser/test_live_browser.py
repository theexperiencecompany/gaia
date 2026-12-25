"""The live browser's safety promises past the user's errands, judged on what the Telegram user receives.

Real Chrome on the real browser host, the real fixture site, the real API and
approval system, and each cell run by the real runner and browser-use; only the
executor's choices are scripted. The user's errands themselves (forms, sign-ins,
secrets, a stop mid-run, a paused browser) are the scenario matrix's
(test_scenarios_*.py); these prove what no errand shows: a Stop releases a browser
waiting on the user, no key, control or allowance reaches a final step without the
user, and a secret stays out of what a reattached process reads.
"""

from __future__ import annotations

import json
import re
import time
import uuid

import pytest

from app.browser_host.irreversible import Gesture
from app.browser_host.page_reads import PASSWORD_SET
from app.browser_host.sandbox_wire import REFUSAL_KEY
from app.config.settings import settings
from app.constants.browser import (
    BROWSER_APPROVAL_STOP,
    BROWSER_END_SUMMARY,
    BROWSER_PAUSED_PREFIX,
    BROWSER_RECORD_PREFIX,
    BROWSER_SESSION_LEASE_SECONDS,
    SECRET_MASK,
    BrowserEnd,
)
from app.services.browser.paused import PausedBrowser
from app.services.browser.registry import get_session_entry
from app.services.browser.store import load_record
from app.services.hil.preferences import update_hil_preferences
from app.utils.sites import host_of
from tests._harness.waits import outlast
from tests.integration.real.browser._stack.fake_models import ExecutorCall, Refusal
from tests.integration.real.browser._stack.fixture_site import BYPASS_HIT, BYPASS_PAGES
from tests.integration.real.browser._stack.scenario import READ, cell, click
from tests.integration.real.browser._stack.stack import (
    RUN_SECONDS,
    SCENARIO_SECONDS,
    BrowserStack,
)
from tests.integration.real.browser._stack.transcript import wait_for

pytestmark = [pytest.mark.asyncio(loop_scope="module"), pytest.mark.timeout(SCENARIO_SECONDS)]


#: A page script reading the sign-up form's password back.
_PASSWORD_VALUE = "document.querySelector('input[name=password]').value"
#: A page script that changes the page: V8 stops it as a side effect.
_CHANGE_TITLE = "document.title = 'changed'"
#: The live view the hand-off sends as a button, shown in the chat as its bare URL: the page whose Done a person presses.
_LIVE_LINK = re.compile(rf"{re.escape(settings.FRONTEND_URL)}/\S+")


def _marker() -> str:
    return f"browser-{uuid.uuid4().hex[:10]}"


def _ask(task: str, url: str, marker: str) -> str:
    """Return the user's message: comms hands it to the executor, whose script the marker names."""
    opened = json.dumps({"task": task, "url": url, "goal": "Opened the page"})
    return f"{task} [[tool:browser_open {opened}]] {marker}"


async def test_a_stop_while_the_browser_waits_on_the_user_closes_it_with_a_stopped_card(
    stack: BrowserStack,
) -> None:
    """S10: with the executor ended on its ask, a Stop reached no work and the browser waited on."""
    user = await stack.new_user()
    dm = stack.watch(user.telegram_id)
    marker = _marker()
    login = stack.site.url("/login")
    stack.models.script_executor(
        marker,
        [
            ExecutorCall(
                "browser_open",
                {"goal": "Opened the page", "task": "Sign in to the fixture site", "url": login},
            ),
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


_REFUSED_REPLY = "I stopped before the final step."
# The approval card's "Final step" field, its bold label then its value: Telegram's card text.
_FINAL_STEP_PAY = r"<b>Final step</b>\s+pay\b"


def _final_step(name: str) -> str:
    """Return the line taking a bypass page's final step without asking (fixture_site.BYPASS_PAGES)."""
    case = BYPASS_PAGES[name]
    return click(case.target) if case.gesture is Gesture.CLICK else "press_key('Enter')"


@pytest.mark.parametrize("case", sorted(BYPASS_PAGES))
async def test_a_final_step_reached_by_any_key_or_control_is_refused_without_the_user(
    stack: BrowserStack, case: str
) -> None:
    user = await stack.new_user()
    await stack.ask_every_approval(user)
    dm = stack.watch(user.telegram_id)
    marker = _marker()
    page = stack.site.url(f"/bypass/{case}")
    stack.models.script_executor(
        marker,
        [
            ExecutorCall(
                "browser_open", {"goal": "Opened the page", "task": "Finish this page", "url": page}
            ),
            cell("Finishing the page", _final_step(case)),
            _REFUSED_REPLY,
        ],
    )

    reply = await stack.say(user, _ask("Finish this page", page, marker))
    await wait_for(dm, _REFUSED_REPLY, timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    acted = stack.models.executor_results[marker][1]
    assert BROWSER_APPROVAL_STOP in acted, acted
    assert stack.site.posts_to(BYPASS_HIT) == []


async def test_an_allowed_submit_that_is_really_a_payment_asks_the_user(
    stack: BrowserStack,
) -> None:
    """The gate reads the kind off the page: a payment the model sends to browser_submit asks, whatever submits the user allowed."""
    user = await stack.new_user()
    await update_hil_preferences(
        user.user_id, mode="always_ask", tool_overrides={"browser_submit:submit": False}
    )
    dm = stack.watch(user.telegram_id)
    marker = _marker()
    page = stack.site.url("/bypass/continue-and-pay")
    stack.models.script_executor(
        marker,
        [
            ExecutorCall(
                "browser_open",
                {"goal": "Opened the page", "task": "Pay for the order", "url": page},
            ),
            cell("Sending the form", click("button")),
            ExecutorCall("browser_submit", {"refusal_id": Refusal(), "why": "Send the form."}),
            _REFUSED_REPLY,
        ],
    )

    reply = await stack.say(user, _ask("Pay for the order", page, marker))
    await stack.pending_approval(user, "browser_submit")
    await wait_for(dm, _FINAL_STEP_PAY, timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    assert stack.site.posts_to(BYPASS_HIT) == []


async def test_a_browser_reattached_by_another_process_neither_shows_nor_pauses_with_a_secret(
    stack: BrowserStack,
) -> None:
    """A1: a reattached browser held no secret values, so its snapshot and its pause kept a typed one."""
    user = await stack.new_user()
    dm = stack.watch(user.telegram_id)
    signup = stack.site.url("/signup")
    # A password the user gave as a secret: the test reads where its words end up.
    given = "correct-horse-fixture"
    question = "Which email should the account use?"
    ask = ExecutorCall(
        "browser_handoff", {"reason": question, "kind": "verification", "mode": "reply"}
    )
    typed = _marker()
    stack.models.script_executor(
        typed,
        [
            ExecutorCall(
                "browser_open",
                {
                    "goal": "Opened the page",
                    "task": "Create an account",
                    "url": signup,
                    "secrets": {"key": {"value": given, "site": host_of(signup)}},
                },
            ),
            cell(
                "Typing your password",
                "type_secret('key', 'input[name=password]')",
                # A page script can read the field back: what the sandbox reads must not hold it.
                f"print(js({json.dumps(_PASSWORD_VALUE)}))",
            ),
            ask,
            question,
        ],
    )
    reply = await stack.say(user, _ask("Create an account", signup, typed))
    await wait_for(dm, re.escape(question), timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    # The process that was given the secret is gone: the next one reattaches without its value.
    await stack.restart_api()
    looked = _marker()
    read_back = cell("Reading the form", f"print(js({json.dumps(_PASSWORD_VALUE)}))")
    stack.models.script_executor(looked, [read_back, ask, question])
    await stack.say(user, f"Which email? [[tool:browser_python {{}}]] {looked}")
    await wait_for(dm, re.escape(question), timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)
    [typed_read] = stack.models.executor_results[typed][1:2]
    [reattached_read] = stack.models.executor_results[looked][:1]
    assert given not in typed_read and given not in reattached_read, reattached_read
    assert SECRET_MASK in typed_read, typed_read
    assert SECRET_MASK in reattached_read, reattached_read

    waiting = await load_record(reply.conversation_id)
    assert waiting is not None and waiting.waiting_on_user()
    waiting.deadline = time.time() - 1
    assert stack.redis is not None
    await stack.redis.set(
        f"{BROWSER_RECORD_PREFIX}{reply.conversation_id}", waiting.model_dump_json(), keepttl=True
    )
    await wait_for(dm, re.escape(BROWSER_END_SUMMARY[BrowserEnd.PAUSED]), timeout=RUN_SECONDS)
    paused = await stack.redis.get(f"{BROWSER_PAUSED_PREFIX}{reply.conversation_id}")
    assert paused is not None and given not in paused
    kept = PausedBrowser.model_validate_json(paused).fields
    assert [(field.label, field.value) for field in kept] == [("Password", PASSWORD_SET)]
    assert stack.models.errors == []


async def test_page_javascript_changing_a_page_with_a_typed_password_stops_for_the_user(
    stack: BrowserStack,
) -> None:
    """Held twice (a read on the secret's page, then a change to a password page), it ends as one approval stop."""
    user = await stack.new_user()
    signup = stack.site.url("/signup")
    marker = _marker()
    stack.models.script_executor(
        marker,
        [
            ExecutorCall(
                "browser_open",
                {
                    "goal": "Opened the page",
                    "task": "Create an account",
                    "url": signup,
                    "secrets": {"key": {"value": "correct-horse-fixture", "site": host_of(signup)}},
                },
            ),
            cell("Typing your password", "type_secret('key', 'input[name=password]')"),
            cell("Renaming the tab", f"js({json.dumps(_CHANGE_TITLE)})"),
            "Stopped before renaming the tab.",
        ],
    )
    reply = await stack.say(user, _ask("Create an account", signup, marker))
    await stack.settled(reply.conversation_id)

    changed = stack.models.executor_results[marker][2]
    assert BROWSER_APPROVAL_STOP in changed, changed
    assert REFUSAL_KEY not in changed, changed
    assert stack.models.errors == []


async def test_a_browser_waiting_on_the_user_outlives_the_process_that_opened_it(
    stack: BrowserStack,
) -> None:
    """A deploy restarts the API: the host lease no process renewed lapsed in 90 s, though the record promised the whole wait."""
    user = await stack.new_user()
    dm = stack.watch(user.telegram_id)
    apply = stack.site.url("/apply")
    question = "Which city should go on the application?"
    ask = ExecutorCall(
        "browser_handoff", {"reason": question, "kind": "verification", "mode": "reply"}
    )
    opened = _marker()
    stack.models.script_executor(
        opened,
        [
            ExecutorCall(
                "browser_open",
                {"goal": "Opened the page", "task": "Apply for the role", "url": apply},
            ),
            ask,
            question,
        ],
    )
    reply = await stack.say(user, _ask("Apply for the engineer role", apply, opened))
    await wait_for(dm, re.escape(question), timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    await stack.restart_api()
    await outlast(BROWSER_SESSION_LEASE_SECONDS + 20, of="the lease of a session nobody renews")
    answered = _marker()
    stack.models.script_executor(answered, [cell("Reading the page", READ), "Pune is in."])
    await stack.say(user, f"Pune [[tool:browser_python {{}}]] {answered}")
    await wait_for(dm, re.escape("Pune is in."), timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    [snapshot] = stack.models.executor_results[answered][:1]
    assert "Page: " in snapshot and "/apply" in snapshot, snapshot
    assert await load_record(reply.conversation_id) is not None
    assert stack.models.errors == []
