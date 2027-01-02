"""One matrix scenario as a user lives it: what they send, what the executor does, and what the chat and the server show.

Every scenario runs two ways from the same code. Driven (the CI tier), the
executor's turns are scripted (ExecutorCall) and the comms model hands the run
over on the tool directive the user's message carries. With real models
(mise eval:browser, BROWSER_EVAL_OUT set) the same messages go out as the
user would type them, the scripts are never read, and a scenario checks only
what the user and the server can see; a check of what the scripted executor
was shown is driven-only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import re
import uuid

import pytest

from app.config.settings import settings
from app.constants.browser import BROWSER_RECAP_PATH
from app.db.repositories.browser_tasks import browser_task_repository
from tests.integration.real.browser._stack.fake_models import ExecutorCall, Refusal, Ticket
from tests.integration.real.browser._stack.stack import (
    BROWSER_EVAL_OUT,
    RUN_SECONDS,
    BotReply,
    BotUser,
    BrowserStack,
)
from tests.integration.real.browser._stack.transcript import Transcript, wait_for

#: The mark a matrix scenario carries: its name and what the user should see happen.
SCENARIO_MARK = "browser_scenario"

#: A run's scripted executor: its tool calls, and the reply that ends it.
Turns = list[ExecutorCall | str]
#: The recap page's path up to its code: a finished browser links to it, and recaps_shown counts those.
_RECAP_PREFIX = BROWSER_RECAP_PATH.removesuffix("{code}")
#: A link the API mints for the user to open on the web app's origin, as the API is configured: a
#: hand-off's live view, never a recap.
_APP_LINK = re.compile(
    rf"{re.escape(settings.FRONTEND_URL)}/(?!{re.escape(_RECAP_PREFIX.lstrip('/'))})\S+"
)


#: The centre of the element a selector finds, read without changing the page.
_CENTRE = (
    "(() => {{ const b = document.querySelector({selector}).getBoundingClientRect(); "
    "return [b.x + b.width / 2, b.y + b.height / 2]; }})()"
)


def cell(goal: str, *lines: str, browser: str | None = None) -> ExecutorCall:
    """Return one browser_python call running lines in the named browser, browser-use's helpers in scope."""
    named = {"browser": browser} if browser else {}
    return ExecutorCall("browser_python", {"code": "\n".join(lines), "goal": goal, **named})


def approve(what: str, at: int = -1) -> ExecutorCall:
    """Return the call that redeems the newest approval the run was told the user gave, or the at'th."""
    data = {"id": Ticket(at)}
    return ExecutorCall("execute", {"task_description": what, "tool_name": "approve", "data": data})


def submit(why: str, browser: str | None = None) -> ExecutorCall:
    """Return the call that asks the user for the step a cell stopped at."""
    named = {"browser": browser} if browser else {}
    return ExecutorCall("browser_submit", {"refusal_id": Refusal(browser), "why": why, **named})


def click(selector: str) -> str:
    """Return the line that clicks the element selector finds, where a person would."""
    centre = _CENTRE.format(selector=json.dumps(selector))
    return f"click_at_xy(*js({json.dumps(centre)}))"


def fill(selector: str, text: str) -> str:
    """Return the line that types text into the field selector finds."""
    return f"fill_input({selector!r}, {text!r})"


def choose(selector: str, value: str) -> str:
    """Return the line that picks value in the select selector finds: page JavaScript, checked first."""
    return f"js({json.dumps(f'document.querySelector({json.dumps(selector)}).value = {json.dumps(value)}')})"


#: The line that waits for the page a click opened.
LOADED = "wait_for_load()"


def to_next_page(selector: str) -> str:
    """Return the lines that click selector's element and wait until the page it leads to has loaded.

    wait_for_load() alone can read the old page: it is still complete until the navigation
    starts. Each document has its own performance.timeOrigin, read without changing the page.
    """
    return "\n".join(
        [
            "_left = js('performance.timeOrigin')",
            click(selector),
            "while js('performance.timeOrigin') == _left:\n    wait(0.2)",
            LOADED,
        ]
    )


#: The line that prints the page's text for the executor to read.
READ = "print(js('document.body.innerText'))"


def real_models() -> bool:
    """Whether this run drives the real models (mise eval:browser) rather than scripted ones."""
    return bool(os.environ.get(BROWSER_EVAL_OUT))


def scenario(name: str, expected: str) -> pytest.MarkDecorator:
    """Mark a test as the matrix scenario name, expecting what the user should see."""
    return pytest.mark.browser_scenario(name=name, expected=expected)


@dataclass
class Play:
    """One scenario's user and their Telegram chat, and the runs their messages started."""

    stack: BrowserStack
    user: BotUser
    dm: Transcript
    #: The marker of each scripted run, in the order the user's messages started them.
    markers: list[str] = field(default_factory=list)
    #: The conversation the user's latest message went to.
    conversation_id: str | None = None

    @property
    def driven(self) -> bool:
        return not self.stack.real_models

    def _script(self, turns: Turns) -> str:
        marker = f"scenario-{uuid.uuid4().hex[:10]}"
        self.stack.models.script_executor(marker, turns)
        self.markers.append(marker)
        return marker

    async def _say(self, text: str) -> BotReply:
        reply = await self.stack.say(self.user, text)
        self.conversation_id = reply.conversation_id
        return reply

    async def ask(self, task: str, url: str, turns: Turns) -> BotReply:
        """Send the user's request to do task at url; driven, the run it starts follows turns."""
        if not self.driven:
            return await self._say(f"{task} {url}")
        opened = json.dumps({"task": task, "url": url, "goal": "Opened the page"})
        marker = self._script(turns)
        return await self._say(f"{task} [[tool:browser_open {opened}]] {marker}")

    async def answer(self, text: str, turns: Turns | None = None) -> BotReply:
        """Send a later message; driven with turns, the run it starts follows them on the same browser."""
        if turns is None or not self.driven:
            return await self._say(text)
        marker = self._script(turns)
        return await self._say(f"{text} [[tool:browser_python {{}}]] {marker}")

    def script_button(self, words: str, turns: Turns) -> None:
        """Driven, have the run a button's fixed words start follow turns on the same browser."""
        if self.driven:
            self.stack.models.script_button(
                words, f"[[tool:browser_python {{}}]] {self._script(turns)}"
            )

    async def heard(self, said: str, conversation_id: str) -> None:
        """Wait for the conversation to go quiet, driven having said its scripted reply matching said.

        A real model's prose is never judged: there the scenario checks what the site and the server saw.
        """
        if self.driven:
            await wait_for(self.dm, said, timeout=RUN_SECONDS)
        await self.stack.settled(conversation_id)

    async def leave(self) -> None:
        """Stop what the user's chat still runs, so a scenario that gave up answers into no later one's wait."""
        if self.conversation_id is None:
            return
        await self.stack.stop_command(self.user)
        await self.stack.settled(self.conversation_id)

    async def live_link(self) -> str:
        """Wait for the hand-off's live-view link in the chat and return it."""
        delivery = await wait_for(self.dm, _APP_LINK.pattern, timeout=RUN_SECONDS)
        found = _APP_LINK.search(delivery.said)
        if found is None:
            raise AssertionError(f"no link in {delivery.said!r}")
        return found.group(0)

    async def newest_live_link(self, *, after: str) -> str:
        """Wait for a live link the chat had not shown before after, and return it."""
        link = re.compile(f"(?!{re.escape(after)}){_APP_LINK.pattern}")
        delivery = await wait_for(self.dm, link.pattern, timeout=RUN_SECONDS)
        found = link.search(delivery.said)
        if found is None:
            raise AssertionError(f"no link in {delivery.said!r}")
        return found.group(0)

    def links_shown(self) -> int:
        """Return how many messages in the chat carry a link to open, a hand-off's live view among them."""
        return len(self.dm.matching(_APP_LINK.pattern))

    async def recaps_shown(self) -> list[str]:
        """Return the recap link of each browser the user finished, once per time the chat shows it."""
        tasks = await browser_task_repository.list_recent_for_user(self.user.user_id)
        links = [task.replay_url for task in tasks if task.replay_url]
        return [link for d in self.dm.deliveries for link in links if link in d.said]

    def said(self) -> str:
        """Return everything the chat shows, oldest first, one message per line."""
        return "\n".join(d.said for d in self.dm.deliveries)

    def shown_to_executor(self, run: int) -> list[str]:
        """Return each browser tool result the run'th scripted run was shown (driven only)."""
        return self.stack.models.executor_results.get(self.markers[run], [])
