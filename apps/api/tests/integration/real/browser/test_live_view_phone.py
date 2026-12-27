"""The live view against real Chromium: a phone's page at its size and sharp, and two phones on one page.

The engine decides both: a Chrome that refuses to restart a running screencast ended
every phone's view, and one that ignores the scale would leave its text blurred.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import io
import json
from typing import Any

import httpx
from PIL import Image
import pytest
import pytest_asyncio
import websockets

from app.browser_host.engine import ChromiumBinary
from app.constants.browser import (
    BROWSER_HOST_KEY_HEADER,
    BROWSER_VIEWPORT_WIDTH,
    BrowserEngine,
)
from tests._harness.waits import until
from tests.integration.real.browser._stack.fixture_site import (
    DEVICE,
    LOCAL_FIXTURE_HOST,
    WATCHED,
    FixtureSite,
)
from tests.integration.real.browser._stack.live_messages import read_live_message
from tests.integration.real.browser._stack.processes import BrowserHost, browser_host
from tests.integration.real.browser._stack.stack import required_binary
from tests.integration.real.browser._stack.tls import FixtureTls, issue

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="module")]

_KEY = "phone-test-key"
_FRAME_SECONDS = 15.0


@pytest.fixture(scope="module")
def tls(tmp_path_factory: pytest.TempPathFactory) -> FixtureTls:
    return issue(tmp_path_factory.mktemp("live-view-tls"), LOCAL_FIXTURE_HOST)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def site(tls: FixtureTls) -> AsyncIterator[FixtureSite]:
    served = FixtureSite(host=LOCAL_FIXTURE_HOST)
    await served.start(tls)
    try:
        yield served
    finally:
        await served.stop()


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def host(
    site: FixtureSite, tls: FixtureTls, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[BrowserHost]:
    directory = tmp_path_factory.mktemp("live-view-phone")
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
        yield chrome
    finally:
        chrome.process.stop()


async def _picture(live: Any, css: tuple[int, int], pixels: tuple[int, int]) -> None:
    """Watch the stream, drawing each picture, until it shows the page at css drawn in pixels."""
    seen: list[tuple[object, object]] = []
    try:
        async with asyncio.timeout(_FRAME_SECONDS):
            while True:
                said = read_live_message(await live.recv())
                if "seq" not in said:
                    continue
                await live.send(json.dumps({"type": "drawn", "seq": said["seq"]}))
                if said["type"] != "picture":
                    continue
                size = Image.open(io.BytesIO(said["jpeg"])).size
                seen.append(((said["width"], said["height"]), size))
                if seen[-1] == (css, pixels):
                    return
    except TimeoutError:
        raise AssertionError(f"never showed {css} drawn in {pixels}; showed {seen}") from None


@pytest.mark.regression
async def test_a_phone_sees_the_page_at_its_own_size_drawn_sharp_and_again_once_turned(
    host: BrowserHost,
) -> None:
    build = ChromiumBinary(required_binary("CHROMIUM_BIN", "google-chrome"), fortress=False)
    # The light build draws no finer than BROWSER_FIT_FIXED_SCALE.
    drawn = 3 if build.has_screens else 2
    async with httpx.AsyncClient(
        base_url=host.url, headers={BROWSER_HOST_KEY_HEADER: _KEY}, timeout=60
    ) as http:
        session = (await http.post("/sessions", json={})).raise_for_status().json()
        await http.post(f"/sessions/{session['session_id']}/holder", json={"holder": "user"})
        async with websockets.connect(session["live_ws"], max_size=None) as live:
            await live.send(json.dumps({"type": "drawn", "seq": 0}))

            for width, height in ((390, 700), (700, 390)):
                await live.send(
                    json.dumps({"type": "viewport", "width": width, "height": height, "scale": 3})
                )
                await _picture(live, (width, height), (width * drawn, height * drawn))


async def test_a_browser_opened_while_another_user_is_on_their_phone_is_an_ordinary_desktop(
    host: BrowserHost,
) -> None:
    """Chrome opens a window on the screen used last: this one was 854 px wide, at a phone's sharpness."""
    async with httpx.AsyncClient(
        base_url=host.url, headers={BROWSER_HOST_KEY_HEADER: _KEY}, timeout=60
    ) as http:
        theirs = await _open_for_user(http)
        async with websockets.connect(theirs["live_ws"], max_size=None) as live:
            await live.send(json.dumps({"type": "drawn", "seq": 0}))
            size = {"type": "viewport", "width": 390, "height": 700, "scale": 2, "touch": True}
            await live.send(json.dumps(size))
            await _picture(live, (390, 700), (780, 1400))

            gaias = (await http.post("/sessions", json={})).raise_for_status().json()

        shape = {"expression": "[devicePixelRatio, innerWidth]", "returnByValue": True}
        seen = await _ask_page(gaias, "Runtime.evaluate", shape)
        assert seen["result"]["value"] == [1, BROWSER_VIEWPORT_WIDTH]


async def _open_for_user(http: httpx.AsyncClient) -> Any:
    session = (await http.post("/sessions", json={})).raise_for_status().json()
    await http.post(f"/sessions/{session['session_id']}/holder", json={"holder": "user"})
    return session


async def _ask_page(session: Any, method: str, params: dict[str, Any]) -> Any:
    """Send one command to the session's tab, as GAIA's own client would."""
    async with websockets.connect(session["cdp_ws"], max_size=None) as cdp:

        async def call(method: str, params: dict[str, Any], page: str | None = None) -> Any:
            command = {"id": 1, "method": method, "params": params}
            await cdp.send(json.dumps(command | ({"sessionId": page} if page else {})))
            while (reply := json.loads(await cdp.recv())).get("id") != 1:
                pass
            assert "error" not in reply, reply
            return reply["result"]

        tabs = (await call("Target.getTargets", {}))["targetInfos"]
        tab = next(t["targetId"] for t in tabs if t["type"] == "page")
        attached = await call("Target.attachToTarget", {"targetId": tab, "flatten": True})
        return await call(method, params, attached["sessionId"])


async def _show(session: Any, url: str) -> None:
    await _ask_page(session, "Page.navigate", {"url": url})


@pytest.mark.regression
async def test_two_phones_on_one_page_both_keep_seeing_it(
    host: BrowserHost, site: FixtureSite
) -> None:
    """Both screens froze: each held the page at its own size, and waited for a picture of that size."""
    async with httpx.AsyncClient(
        base_url=host.url, headers={BROWSER_HOST_KEY_HEADER: _KEY}, timeout=60
    ) as http:
        session = await _open_for_user(http)
        await _show(session, site.url(WATCHED))
        async with (
            websockets.connect(session["live_ws"], max_size=None) as one,
            websockets.connect(session["live_ws"], max_size=None) as other,
        ):
            for live, height in ((one, 700), (other, 640)):
                await live.send(json.dumps({"type": "drawn", "seq": 0}))
                await live.send(
                    json.dumps({"type": "viewport", "width": 390, "height": height, "scale": 2})
                )
            for scrolls, height in ((one, 700), (other, 640), (one, 700)):
                wheel = {"type": "mouse", "event": "mouseWheel", "x": 200, "y": 300}
                await scrolls.send(json.dumps({**wheel, "deltaX": 0, "deltaY": 300}))
                size = (390, height)
                await asyncio.gather(
                    *(_picture(live, size, (780, height * 2)) for live in (one, other))
                )


async def _title_becomes(http: httpx.AsyncClient, session: Any, wanted: str) -> None:
    seen = ""

    async def _is() -> bool:
        nonlocal seen
        info = await http.get(f"/sessions/{session['session_id']}")
        seen = str(info.raise_for_status().json()["title"])
        return seen == wanted

    await until(_is, f"the page for a {wanted}", within=_FRAME_SECONDS, seen=lambda: seen)


async def test_a_phone_gets_a_sites_mobile_page_and_gaia_its_desktop_one_again(
    host: BrowserHost, site: FixtureSite
) -> None:
    async with httpx.AsyncClient(
        base_url=host.url, headers={BROWSER_HOST_KEY_HEADER: _KEY}, timeout=60
    ) as http:
        session = await _open_for_user(http)
        await _show(session, site.url(DEVICE))
        await _title_becomes(http, session, "computer")
        async with websockets.connect(session["live_ws"], max_size=None) as live:
            await live.send(json.dumps({"type": "drawn", "seq": 0}))
            size = {"type": "viewport", "width": 390, "height": 700, "scale": 2}
            await live.send(json.dumps({**size, "touch": True}))
            await _title_becomes(http, session, "phone")

            await http.post(f"/sessions/{session['session_id']}/holder", json={"holder": "agent"})
            await _show(session, site.url(f"{DEVICE}?again=1"))
            await _title_becomes(http, session, "computer")


async def test_a_page_with_something_filled_in_is_not_opened_again_for_a_phone(
    host: BrowserHost, site: FixtureSite
) -> None:
    async with httpx.AsyncClient(
        base_url=host.url, headers={BROWSER_HOST_KEY_HEADER: _KEY}, timeout=60
    ) as http:
        session = await _open_for_user(http)
        await _show(session, site.url(f"{DEVICE}?filled=Ada"))
        async with websockets.connect(session["live_ws"], max_size=None) as live:
            await live.send(json.dumps({"type": "drawn", "seq": 0}))
            size = {"type": "viewport", "width": 390, "height": 700, "scale": 2, "touch": True}
            await live.send(json.dumps(size))
            await _picture(live, (390, 700), (780, 1400))

            await asyncio.sleep(1)
            await _title_becomes(http, session, "computer")
