"""The live page used as the user's own browser, against real Chromium.

Their side scrolls, points and types by itself, so it must be told in time what it needs:
the screens ahead, how a link looks under the mouse, where the page takes typing. And the
real page must end up exactly where the user is, whatever it was moved through to picture it.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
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
    LOCAL_FIXTURE_HOST,
    USED,
    FixtureSite,
)
from tests.integration.real.browser._stack.live_messages import read_live_message
from tests.integration.real.browser._stack.processes import BrowserHost, browser_host
from tests.integration.real.browser._stack.stack import required_binary
from tests.integration.real.browser._stack.tls import issue

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="module")]

_KEY = "live-page-test-key"
_WAIT_SECONDS = 15.0
_WIDTH, _HEIGHT = 1000, 600
_LINK, _MENU, _NAME = (20, 60), (20, 100), (20, 140)


class _Laptop:
    """A laptop's live view: everything it was told, newest last."""

    def __init__(self, http: httpx.AsyncClient, session: dict[str, Any], live: Any) -> None:
        self.http, self.session, self.live = http, session, live
        self.told: list[dict[str, Any]] = []
        self._heard = asyncio.Event()

    async def listen(self) -> None:
        async for raw in self.live:
            said = read_live_message(raw)
            self.told.append(said)
            if "seq" in said:
                await self.say(type="drawn", seq=said["seq"])
            self._heard.set()

    async def say(self, **message: Any) -> None:
        await self.live.send(json.dumps(message))

    async def until(
        self, holds: Callable[[dict[str, Any]], bool], since: int = 0
    ) -> dict[str, Any]:
        """Return the first message since a point that holds."""
        try:
            async with asyncio.timeout(_WAIT_SECONDS):
                while True:
                    for said in self.told[since:]:
                        if holds(said):
                            return said
                    self._heard.clear()
                    await self._heard.wait()
        except TimeoutError:
            told = [said["type"] for said in self.told[since:]]
            raise AssertionError(f"never told it; told {told}") from None

    async def mouse(self, event: str, at: tuple[int, int], **more: Any) -> None:
        await self.say(type="mouse", event=event, x=at[0], y=at[1], **more)

    async def click(self, at: tuple[int, int]) -> None:
        await self.mouse("mousePressed", at, button="left", buttons=1, clickCount=1)
        await self.mouse("mouseReleased", at, button="left", clickCount=1)

    async def page_says(self, wanted: str) -> None:
        """Wait for the page's own title, the one thing only the page decides."""
        said = ""

        async def says() -> bool:
            nonlocal said
            said = await self._title()
            return said == wanted

        await until(says, f"the page saying {wanted!r}", within=_WAIT_SECONDS, seen=lambda: said)

    async def _title(self) -> str:
        info = await self.http.get(f"/sessions/{self.session['session_id']}")
        return str(info.raise_for_status().json()["title"])


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def host_and_site(
    tmp_path_factory: pytest.TempPathFactory,
) -> AsyncIterator[tuple[BrowserHost, FixtureSite]]:
    directory = tmp_path_factory.mktemp("live-page-in-use")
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
async def laptop(host_and_site: tuple[BrowserHost, FixtureSite]) -> AsyncIterator[_Laptop]:
    host, site = host_and_site
    async with httpx.AsyncClient(
        base_url=host.url, headers={BROWSER_HOST_KEY_HEADER: _KEY}, timeout=30
    ) as http:
        session = (await http.post("/sessions", json={})).raise_for_status().json()
        await _open(session, site.url(USED))
        await http.post(f"/sessions/{session['session_id']}/holder", json={"holder": "user"})
        async with websockets.connect(session["live_ws"], max_size=None) as live:
            using = _Laptop(http, session, live)
            listening = asyncio.create_task(using.listen())
            await using.say(type="drawn", seq=0)
            await using.say(type="viewport", width=_WIDTH, height=_HEIGHT, scale=2)
            await using.until(lambda said: said["type"] == "look" and bool(said["look"]["fields"]))
            yield using
            listening.cancel()
        await http.delete(f"/sessions/{session['session_id']}")


async def _open(session: dict[str, Any], url: str) -> None:
    """Open url in the session's tab, as GAIA's own client would."""
    async with websockets.connect(session["cdp_ws"], max_size=None) as gaia:

        async def ask(method: str, page: str | None = None, **params: Any) -> dict[str, Any]:
            command = {"id": 1, "method": method, "params": params}
            await gaia.send(json.dumps(command | ({"sessionId": page} if page else {})))
            while (reply := json.loads(await gaia.recv())).get("id") != 1:
                pass
            return dict(reply["result"])

        tabs = (await ask("Target.getTargets"))["targetInfos"]
        tab = next(t["targetId"] for t in tabs if t["type"] == "page")
        attached = await ask("Target.attachToTarget", targetId=tab, flatten=True)
        await ask("Page.navigate", attached["sessionId"], url=url)


def _colour(jpeg: bytes, x: int, y: int) -> tuple[int, int, int]:
    """Return the colour drawn at a page point, on a 0-2 scale a channel so JPEG cannot blur it."""
    pixel = Image.open(io.BytesIO(jpeg)).convert("RGB").getpixel((x * 2, y * 2))
    assert isinstance(pixel, tuple)
    red, green, blue = (round(channel / 127) for channel in pixel[:3])
    return red, green, blue


async def test_the_screens_ahead_are_there_before_the_user_scrolls_to_them(
    laptop: _Laptop,
) -> None:
    ahead = await laptop.until(lambda said: said["type"] == "screen" and said["index"] == 3)

    assert ahead["y"] == 3 * _HEIGHT
    assert Image.open(io.BytesIO(ahead["jpeg"])).size == (_WIDTH * 2, _HEIGHT * 2)
    # The header stuck to the screen is not in it: the viewer keeps that in place by itself.
    look = next(said["look"] for said in reversed(laptop.told) if said["type"] == "look")
    assert look["stuck"] == [[0, 0, _WIDTH, 40]]
    top = await laptop.until(lambda said: said["type"] == "picture")
    assert _colour(top["jpeg"], 900, 20) == (2, 0, 0)
    assert _colour(ahead["jpeg"], 900, 20) != (2, 0, 0)


async def test_the_page_goes_where_the_user_scrolled_and_hears_only_their_scrolling(
    laptop: _Laptop,
) -> None:
    await laptop.until(lambda said: said["type"] == "screen" and said["index"] == 4)
    since = len(laptop.told)

    await laptop.say(type="scroll", y=1500)

    await laptop.until(lambda said: said["type"] == "picture" and said["y"] == 1500, since)
    # Its own script writes down each place it hears it is at: never one it was only pictured at.
    await laptop.page_says("heard 1500")


async def test_a_links_look_under_the_mouse_is_there_before_the_mouse_is(laptop: _Laptop) -> None:
    hover = await laptop.until(lambda said: said["type"] == "hover")
    at = next(
        i
        for i, look in enumerate(hover["looks"])
        if look["box"][0] <= _LINK[0] <= look["box"][0] + look["box"][2]
        and look["box"][1] <= _LINK[1] <= look["box"][1] + look["box"][3]
    )
    start = sum(look["bytes"] for look in hover["looks"][:at])
    jpeg = hover["jpeg"][start : start + hover["looks"][at]["bytes"]]

    # The page turns it green under the mouse, and shows no such thing now.
    assert _colour(jpeg, 2, 2) == (0, 1, 0)
    assert not any(said["type"] == "patch" for said in laptop.told)


async def test_a_menu_the_mouse_opened_stays_open_while_the_user_reads_it(laptop: _Laptop) -> None:
    await laptop.until(lambda said: said["type"] == "screen" and said["index"] == 5)
    since = len(laptop.told)

    await laptop.mouse("mouseMoved", _MENU, move=1)

    await laptop.until(lambda said: said == {"type": "moved", "move": 1}, since)
    await laptop.page_says("menu open")
    opened = await laptop.until(lambda said: said["type"] == "patch", since)
    assert opened["box"][3] >= 100
    # Moving the page to picture it would close the menu.
    await asyncio.sleep(1.5)
    await laptop.page_says("menu open")


async def test_what_is_typed_lands_in_the_field_it_was_typed_in(laptop: _Laptop) -> None:
    look = next(said["look"] for said in reversed(laptop.told) if said["type"] == "look")
    [name, secret] = look["fields"]
    assert (name["kind"], name["type"], name["value"]) == ("line", "text", "Ada")
    # A password goes from the user to the page and never back.
    assert (secret["type"], secret["value"]) == ("password", None)

    await laptop.say(type="text", text="Grace", field=name["id"], replace=True, edited=True)
    await laptop.page_says("name Grace")

    # Emptied, and the page hears that too.
    await laptop.say(type="text", text="", field=name["id"], replace=True, edited=True)
    await laptop.page_says("name")


async def test_gaia_gets_the_page_back_where_the_user_left_it_and_undressed(
    laptop: _Laptop,
) -> None:
    await laptop.say(type="scroll", y=1500)

    await laptop.http.post(
        f"/sessions/{laptop.session['session_id']}/holder", json={"holder": "agent"}
    )

    async with websockets.connect(laptop.session["cdp_ws"], max_size=None) as gaia:
        await gaia.send(json.dumps({"id": 1, "method": "Target.getTargets"}))
        while (reply := json.loads(await gaia.recv())).get("id") != 1:
            pass
        tab = next(t for t in reply["result"]["targetInfos"] if t["type"] == "page")
        await gaia.send(
            json.dumps(
                {
                    "id": 2,
                    "method": "Target.attachToTarget",
                    "params": {"targetId": tab["targetId"], "flatten": True},
                }
            )
        )
        while (reply := json.loads(await gaia.recv())).get("id") != 2:
            pass
        read = "[document.documentElement.dataset.gaiaView ?? '', devicePixelRatio, innerWidth]"
        await gaia.send(
            json.dumps(
                {
                    "id": 3,
                    "method": "Runtime.evaluate",
                    "params": {"expression": read, "returnByValue": True},
                    "sessionId": reply["result"]["sessionId"],
                }
            )
        )
        while (reply := json.loads(await gaia.recv())).get("id") != 3:
            pass
    assert reply["result"]["result"]["value"] == ["", 1, 1280]
