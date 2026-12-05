"""The live browser's safety promises past the user's errands, judged on what the Telegram user receives.

Real Chrome on the real browser host, the real fixture site, the real API and
approval system; only the executor's and Jev's choices are scripted. The user's
errands themselves (forms, sign-ins, secrets, a stop mid-run, a paused browser)
are the scenario matrix's (test_scenarios_*.py); these prove what no errand
shows: Jev stops before a submit, a Stop releases a browser waiting on the
user, and no key, control or allowance reaches a final step without the user.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid

import pytest

from app.constants.browser import (
    BROWSER_END_SUMMARY,
    BROWSER_PAUSED_PREFIX,
    BROWSER_RECORD_PREFIX,
    BROWSER_SESSION_LEASE_SECONDS,
    GOING_IN_CIRCLES_ENDED,
    PAGE_STATE_REVISITS,
    BrowserEnd,
)
from app.services.browser.registry import get_session_entry
from app.services.browser.store import load_record
from app.services.hil.preferences import update_hil_preferences
from app.utils.sites import host_of
from tests.integration.real.browser._stack.fake_models import ExecutorCall, JevMove, Text, Ticket
from tests.integration.real.browser._stack.fixture_site import (
    BYPASS_HIT,
    BYPASS_PAGES,
    FORM_RECEIVED,
    INPLACE_LOGIN,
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
    return f"browser-{uuid.uuid4().hex[:10]}"


def _ask(task: str, url: str, marker: str) -> str:
    """Return the user's message: comms hands it to the executor, whose script the marker names."""
    opened = json.dumps({"task": task, "url": url})
    return f"{task} [[tool:browser_open {opened}]] {marker}"


def _act(*steps: dict[str, object]) -> ExecutorCall:
    return ExecutorCall("browser_act", {"steps": list(steps)})


async def test_browser_act_fills_a_forms_fields_in_one_jev_burst_and_the_user_approves_its_submit(
    stack: BrowserStack,
) -> None:
    user = await stack.new_user()
    await stack.ask_every_approval(user)
    dm = stack.watch(user.telegram_id)
    marker = _marker()
    form = stack.site.url("/form")
    # The typed value carries the marker: Jev's goal is written from the fields' values.
    typed = f"Aryan {marker}"
    stack.models.script(
        marker,
        jev=[
            JevMove("TYPE_TEXT", "Text input", value=typed),
            JevMove("SELECT", "Dropdown", option="Two"),
            JevMove("DONE"),
        ],
    )
    stack.models.script_executor(
        marker,
        [
            ExecutorCall("browser_open", {"task": "Fill the web form", "url": form}),
            _act(
                {"action": "type", "index": Text("Text input"), "text": typed},
                {"action": "select", "index": Text("Dropdown"), "option": "Two"},
                {"action": "click", "index": Text("Checkbox 2")},
            ),
            ExecutorCall(
                "browser_submit",
                {
                    "index": Text("Submit"),
                    "label": "Submit",
                    "site": "localhost",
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
    # The two fields went in one burst; the checkbox click ran on its own after it.
    acted = next(r for r in stack.models.executor_results[marker] if "Jev filled these" in r)
    assert "3. " in acted
    (sent,) = stack.site.posts_to("/submitted-form.html")
    assert sent.fields["my-text"] == [typed]
    assert sent.fields["my-select"] == ["2"]
    assert sent.fields["my-check"] == ["on", "on"]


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
# The approval card's "Final step" field, its bold label then its value: Telegram's card text.
_FINAL_STEP_PAY = r"<b>Final step</b>\s+pay\b"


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
            ExecutorCall("browser_open", {"task": "Pay for the order", "url": page}),
            ExecutorCall(
                "browser_submit",
                {
                    "index": Text("Continue and pay"),
                    "label": "Continue and pay",
                    "site": "localhost",
                    "why": "Send the form.",
                },
            ),
            _REFUSED_REPLY,
        ],
    )

    reply = await stack.say(user, _ask("Pay for the order", page, marker))
    await stack.pending_approval(user, "browser_submit")
    await wait_for(dm, _FINAL_STEP_PAY, timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    assert stack.site.posts_to(BYPASS_HIT) == []


async def test_next_and_back_forever_stops_going_in_circles(stack: BrowserStack) -> None:
    """Regression: the real model went Next and Back on the application form until the scenario gave up."""
    user = await stack.new_user()
    dm = stack.watch(user.telegram_id)
    marker = _marker()
    apply = stack.site.url("/apply")
    circling = "I'm stuck going back and forth on the application."
    # The one message the run ends on, up to its counted part (GOING_IN_CIRCLES_ENDED).
    ended = re.escape(GOING_IN_CIRCLES_ENDED.split("{count}")[0].format(page="Apply"))
    back_and_forth = [
        call
        for _ in range(PAGE_STATE_REVISITS)
        for call in (_act({"action": "click", "index": Text("Next")}), _act({"action": "go_back"}))
    ]
    stack.models.script_executor(
        marker,
        [
            ExecutorCall("browser_open", {"task": "Apply", "url": apply}),
            _act(
                {"action": "type", "index": Text("Full name"), "text": "Ada Lovelace"},
                {"action": "type", "index": Text("Email"), "text": "ada@example.com"},
                {"action": "type", "index": Text("City"), "text": "London"},
            ),
            *back_and_forth,
            circling,
        ],
    )

    reply = await stack.say(user, _ask("Apply", apply, marker))
    await wait_for(dm, ended, timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    assert len(dm.matching(ended)) == 1, [d.said for d in dm.deliveries]
    assert not dm.matching(re.escape(circling))
    assert len(dm.matching("recap of the run")) == 1
    assert await load_record(reply.conversation_id) is None
    # The run stop ended it before the model's next turn: the rest of the script never ran.
    ran = stack.models.calls_for(marker, "executor")
    assert ran < len(back_and_forth) + 3, ran


async def test_a_password_refused_in_place_is_not_typed_again(stack: BrowserStack) -> None:
    """Most sites answer a wrong password on the same URL; the retry is refused all the same."""
    user = await stack.new_user()
    dm = stack.watch(user.telegram_id)
    marker = _marker()
    login = stack.site.url(INPLACE_LOGIN)
    told = "The site says that password is incorrect."
    secrets = {
        "password": {"value": "NotMyPassword1", "site": host_of(login)}
    }  # pragma: allowlist secret
    sign_in = _act(
        {"action": "type", "index": Text("Password"), "text": "<secret>password</secret>"},
        {"action": "click", "index": Text("Sign in")},
    )
    stack.models.script_executor(
        marker,
        [
            ExecutorCall("browser_open", {"task": "Sign in", "url": login, "secrets": secrets}),
            sign_in,
            sign_in,
            told,
        ],
    )

    reply = await stack.say(user, _ask("Sign in", login, marker))
    await wait_for(dm, re.escape(told), timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    assert stack.models.errors == []
    results = stack.models.executor_results[marker]
    assert "refused that password" in results[2], results


async def test_a_browser_reattached_by_another_process_neither_shows_nor_pauses_with_a_secret(
    stack: BrowserStack,
) -> None:
    """A1: a reattached browser held no secret values, so its snapshot and its pause kept a typed one."""
    user = await stack.new_user()
    dm = stack.watch(user.telegram_id)
    apply = stack.site.url("/apply")
    # A name the user typed as a secret: the test reads where its words end up.
    given = "Ada Lovelace Fixture"
    question = "Which city should go on the application?"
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
                    "task": "Apply for the engineer role",
                    "url": apply,
                    "secrets": {"key": {"value": given, "site": host_of(apply)}},
                },
            ),
            _act({"action": "type", "index": Text("Full name"), "text": "<secret>key</secret>"}),
            ask,
            question,
        ],
    )
    reply = await stack.say(user, _ask("Apply for the engineer role", apply, typed))
    await wait_for(dm, re.escape(question), timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    # The process that was given the secret is gone: the next one reattaches without its value.
    await stack.restart_api()
    looked = _marker()
    stack.models.script_executor(looked, [ExecutorCall("browser_snapshot", {}), ask, question])
    await stack.say(user, f"Which city? [[tool:browser_snapshot {{}}]] {looked}")
    await wait_for(dm, re.escape(question), timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)
    [snapshot] = stack.models.executor_results[looked][:1]
    assert "Full name = " in snapshot and given not in snapshot

    waiting = await load_record(reply.conversation_id)
    assert waiting is not None and waiting.waiting_on_user()
    waiting.deadline = time.time() - 1
    assert stack.redis is not None
    await stack.redis.set(
        f"{BROWSER_RECORD_PREFIX}{reply.conversation_id}", waiting.model_dump_json(), keepttl=True
    )
    await wait_for(dm, re.escape(BROWSER_END_SUMMARY[BrowserEnd.PAUSED]), timeout=RUN_SECONDS)
    paused = await stack.redis.get(f"{BROWSER_PAUSED_PREFIX}{reply.conversation_id}")
    assert paused is not None and "Full name" in paused and given not in paused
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
        [ExecutorCall("browser_open", {"task": "Apply for the role", "url": apply}), ask, question],
    )
    reply = await stack.say(user, _ask("Apply for the engineer role", apply, opened))
    await wait_for(dm, re.escape(question), timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    await stack.restart_api()
    # Past the lease the host gives a session nobody renews.
    await asyncio.sleep(BROWSER_SESSION_LEASE_SECONDS + 20)
    answered = _marker()
    stack.models.script_executor(answered, [ExecutorCall("browser_snapshot", {}), "Pune is in."])
    await stack.say(user, f"Pune [[tool:browser_snapshot {{}}]] {answered}")
    await wait_for(dm, re.escape("Pune is in."), timeout=RUN_SECONDS)
    await stack.settled(reply.conversation_id)

    [snapshot] = stack.models.executor_results[answered][:1]
    assert "<page>" in snapshot and "/apply" in snapshot, snapshot
    assert await load_record(reply.conversation_id) is not None
    assert stack.models.errors == []
