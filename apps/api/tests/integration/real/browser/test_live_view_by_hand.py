"""The live view as the user's own browser, against real Chromium: nothing a page does leaves them stuck.

A dropdown's list, a date picker, a dialog and a new window are drawn by the browser, not
the page, so the stream alone shows none of them. Each is done here the way a viewer does
it, over the live socket, and checked by what the page itself then says in its title.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator, Callable
import contextlib
import io
import json
from typing import Any

import httpx
from PIL import Image
import pytest
import pytest_asyncio
import websockets

from app.constants.browser import BROWSER_HOST_KEY_HEADER, BrowserEngine
from tests._harness.waits import until
from tests.integration.real.browser._stack.fixture_site import (
    BY_HAND,
    LOCAL_FIXTURE_HOST,
    FixtureSite,
)
from tests.integration.real.browser._stack.processes import BrowserHost, browser_host
from tests.integration.real.browser._stack.stack import required_binary
from tests.integration.real.browser._stack.tls import issue

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="module")]

_KEY = "by-hand-test-key"
_WAIT_SECONDS = 10.0

_CODE_AT, _PLAIN_AT = (30, 150), (100, 220)
_ASK_AT, _NAME_AT, _SIGN_IN_AT = (100, 280), (100, 340), (100, 400)
_PARTNER_AT = (100, 520)
_ALLOW_AT = (100, 40)
#: Darker than this is something drawn on the white page; a button's face is 239.
_DRAWN_BELOW = 250


class _User:
    """The user holding one browser: their live view, and what the front page says it took."""

    def __init__(self, http: httpx.AsyncClient, session: dict[str, Any]) -> None:
        self.http = http
        self.session = session
        self.live: Any = None
        self.controls: list[dict[str, Any]] = []
        self.question: dict[str, Any] | None = None
        #: The title of the page last pictured; None before the first picture.
        self.pictured: str | None = None
        self._picture: dict[str, Any] | None = None
        self._heard = asyncio.Event()
        self._watching: asyncio.Task[None] | None = None

    async def open_live_view(self) -> None:
        self.live = await websockets.connect(self.session["live_ws"], max_size=None)
        self.pictured = None
        self._watching = asyncio.create_task(self._watch())
        await self.say(type="drawn", seq=0)

    async def leave(self) -> None:
        await self.live.close()
        assert self._watching is not None
        await self._watching

    async def _watch(self) -> None:
        # The view closing under a picture's answer is how every test ends.
        with contextlib.suppress(websockets.ConnectionClosed):
            await self._hear()

    async def _hear(self) -> None:
        async for raw in self.live:
            said = json.loads(raw)
            match said["type"]:
                case "frame":
                    self.pictured, self._picture = said["title"], said
                    await self.say(type="drawn", seq=said["seq"])
                case "controls":
                    self.controls = said["controls"]
                case "question":
                    self.question = said["question"]
            self._heard.set()

    async def until(self, holds: Callable[[], bool]) -> None:
        """Return once what the live view has told holds."""
        async with asyncio.timeout(_WAIT_SECONDS):
            while not holds():
                self._heard.clear()
                await self._heard.wait()

    async def say(self, **message: Any) -> None:
        await self.live.send(json.dumps(message))

    async def click(self, at: tuple[int, int]) -> None:
        for event in ("mousePressed", "mouseReleased"):
            await self.say(type="mouse", event=event, x=at[0], y=at[1], button="left", clickCount=1)

    def sees_something_at(self, at: tuple[int, int]) -> bool:
        """Whether the page last pictured has anything drawn there, so a person could press it."""
        if self._picture is None:
            return False
        with Image.open(io.BytesIO(base64.b64decode(self._picture["data"]))) as picture:
            scale = picture.width / self._picture["cssWidth"]
            shade = picture.convert("L").getpixel((int(at[0] * scale), int(at[1] * scale)))
        assert isinstance(shade, int)
        return shade < _DRAWN_BELOW

    async def title(self) -> str:
        info = await self.http.get(f"/sessions/{self.session['session_id']}")
        return str(info.raise_for_status().json()["title"])

    async def until_title(self, wanted: str) -> None:
        """Ask the host, the only one that says it, until the front page's title is wanted."""
        said = ""

        async def says() -> bool:
            nonlocal said
            said = await self.title()
            return said == wanted

        await until(says, f"the page saying {wanted!r}", within=_WAIT_SECONDS, seen=lambda: said)

    async def until_asked(self, after: int = 0) -> dict[str, Any]:
        await self.until(lambda: self.question is not None and self.question["number"] > after)
        assert self.question is not None
        return self.question

    async def control(self, kind: str) -> dict[str, Any]:
        await self.until(lambda: any(c["kind"] == kind for c in self.controls))
        [found] = [c for c in self.controls if c["kind"] == kind]
        return found


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def host_and_site(
    tmp_path_factory: pytest.TempPathFactory,
) -> AsyncIterator[tuple[BrowserHost, FixtureSite]]:
    directory = tmp_path_factory.mktemp("live-view-by-hand")
    tls = issue(directory, LOCAL_FIXTURE_HOST)
    site = FixtureSite(host=LOCAL_FIXTURE_HOST)
    await site.start(tls)
    chrome = browser_host(
        BrowserEngine.CHROMIUM,
        required_binary("CHROMIUM_BIN", "google-chrome"),
        _KEY,
        (site.origins, tls.ca_file),
        directory,
    )
    chrome.process.start()
    try:
        await chrome.wait_ready()
        yield chrome, site
    finally:
        chrome.process.stop()
        await site.stop()


@pytest_asyncio.fixture(loop_scope="module")
async def user(host_and_site: tuple[BrowserHost, FixtureSite]) -> AsyncIterator[_User]:
    host, site = host_and_site
    async with httpx.AsyncClient(
        base_url=host.url, headers={BROWSER_HOST_KEY_HEADER: _KEY}, timeout=30
    ) as http:
        session = (await http.post("/sessions", json={})).raise_for_status().json()
        await _gaia_opens(session, site.url(BY_HAND))
        await http.post(f"/sessions/{session['session_id']}/holder", json={"holder": "user"})
        holding = _User(http, session)
        await holding.until_title("By hand")
        await holding.open_live_view()
        await holding.until(lambda: holding.pictured is not None)
        yield holding
        await holding.leave()
        await http.delete(f"/sessions/{session['session_id']}")


async def _gaia_opens(session: dict[str, Any], url: str) -> None:
    async with websockets.connect(session["cdp_ws"], max_size=None) as gaia:

        async def ask(method: str, session_id: str | None = None, **params: Any) -> dict[str, Any]:
            named = {} if session_id is None else {"sessionId": session_id}
            await gaia.send(json.dumps({"id": 1, "method": method, "params": params, **named}))
            while (reply := json.loads(await gaia.recv())).get("id") != 1:
                pass
            return dict(reply["result"])

        targets = (await ask("Target.getTargets"))["targetInfos"]
        # Google Chrome lists more than pages: its tabs, and its own workers.
        page = next(target for target in targets if target["type"] == "page")
        attached = await ask("Target.attachToTarget", targetId=page["targetId"], flatten=True)
        await ask("Page.navigate", attached["sessionId"], url=url)


@pytest.mark.regression
async def test_a_dropdown_is_offered_to_the_users_own_device_and_takes_its_pick(
    user: _User,
) -> None:
    dropdown = await user.control("select")

    assert (dropdown["x"], dropdown["y"]) == (20, 20)
    assert (dropdown["width"], dropdown["height"]) == (200, 40)
    assert dropdown["selected"] == 0
    assert [(o["label"], o["group"], o["disabled"]) for o in dropdown["options"]] == [
        ("One", "", False),
        ("Two", "More", True),
        ("Three", "More", False),
    ]
    # The page itself refuses a disabled line, whatever a viewer says.
    await user.say(type="pick", id=dropdown["id"], choice=1)
    await user.say(type="pick", id=dropdown["id"], choice=2)
    await user.until_title("list Three")
    await user.until(lambda: [c["selected"] for c in user.controls if c["kind"] == "select"] == [2])


@pytest.mark.regression
async def test_a_date_is_picked_on_the_users_own_device(user: _User) -> None:
    day = await user.control("date")
    assert day["min"] == "2026-01-01"

    await user.say(type="pick", id=day["id"], choice="2026-12-25")

    await user.until_title("day 2026-12-25")


@pytest.mark.regression
@pytest.mark.parametrize(
    "given",
    [{"text": "482913\n", "paste": True}, {"text": "482913", "replace": True}],
    ids=["pasted", "autofilled"],
)
async def test_a_code_fills_all_six_boxes_the_way_the_page_spreads_it(
    user: _User, given: dict[str, Any]
) -> None:
    await user.click(_CODE_AT)
    await user.say(type="text", **given)

    await user.until_title("code 482913")


async def test_text_pasted_into_a_plain_field_is_typed(user: _User) -> None:
    await user.click(_PLAIN_AT)
    await user.say(type="text", text="from my phone", paste=True)

    await user.until_title("plain from my phone")


@pytest.mark.regression
async def test_a_page_that_asks_waits_for_the_users_answer_and_then_goes_on(user: _User) -> None:
    await user.click(_ASK_AT)
    asked = await user.until_asked()
    assert (asked["kind"], asked["message"], asked["site"]) == (
        "confirm",
        "Delete it?",
        LOCAL_FIXTURE_HOST,
    )
    # What is typed behind the question goes nowhere, and nothing waits behind it.
    await user.say(type="text", text="lost")
    await user.say(type="answer", number=asked["number"], accept=True)
    await user.until_title("confirmed true")

    await user.click(_NAME_AT)
    named = await user.until_asked(after=asked["number"])
    assert (named["kind"], named["answer"]) == ("prompt", "Sam")
    # A second tap on the first question's OK does not answer this one.
    await user.say(type="answer", number=asked["number"], accept=False)
    await user.say(type="answer", number=named["number"], accept=True, text="Ada")
    await user.until_title("named Ada")

    await user.click(_PLAIN_AT)
    await user.say(type="text", text="still works")
    await user.until_title("plain still works")


@pytest.mark.regression
async def test_a_phone_that_comes_back_mid_question_is_asked_again(user: _User) -> None:
    await user.click(_ASK_AT)
    asked = await user.until_asked()
    await user.leave()
    user.question = None

    await user.open_live_view()
    await user.say(type="viewport", width=390, height=700, scale=2)
    again = await user.until_asked()
    assert again["number"] == asked["number"]
    await user.say(type="answer", number=again["number"], accept=False)

    await user.until_title("confirmed false")
    await user.until(lambda: user.pictured is not None)


@pytest.mark.regression
async def test_gaia_taking_the_browser_back_answers_no_to_a_question_left_open(
    user: _User,
) -> None:
    await user.click(_ASK_AT)
    await user.until_asked()

    given = await user.http.post(
        f"/sessions/{user.session['session_id']}/holder", json={"holder": "agent"}
    )

    assert given.status_code == 204
    await user.until_title("confirmed false")


@pytest.mark.regression
async def test_a_sign_in_popup_comes_to_the_front_and_gives_way_when_it_closes(
    user: _User,
) -> None:
    await user.click(_SIGN_IN_AT)
    await user.until_title("Popup")
    await user.until(lambda: user.pictured == "Popup")

    await user.click(_ALLOW_AT)

    await user.until_title("signed in ok")


@pytest.mark.regression
async def test_a_popup_opened_from_another_sites_frame_comes_to_the_front(user: _User) -> None:
    # The frame loads after the page around it: pressed before it is drawn, there is no button yet.
    await user.until(lambda: user.sees_something_at(_PARTNER_AT))
    await user.click(_PARTNER_AT)

    await user.until(lambda: user.pictured == "Popup")


@pytest.mark.regression
async def test_a_sign_in_popup_left_open_comes_back_when_its_button_is_pressed_again(
    user: _User,
) -> None:
    """Regression: Google's button reuses its window, so its second press looked dead."""
    await user.click(_SIGN_IN_AT)
    await user.until(lambda: user.pictured == "Popup")
    for holder in ("agent", "user"):
        await user.http.post(
            f"/sessions/{user.session['session_id']}/holder", json={"holder": holder}
        )
    await user.until(lambda: user.pictured == "By hand")

    await user.click(_SIGN_IN_AT)

    await user.until(lambda: user.pictured == "Popup")
