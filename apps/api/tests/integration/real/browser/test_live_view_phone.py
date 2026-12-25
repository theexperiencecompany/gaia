"""The live view on a phone, against real Chromium: the page takes the phone's size and is drawn sharp.

The engine decides both: a Chrome that refuses to restart a running screencast ended
every phone's view, and one that ignores the scale would leave its text blurred.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator
import io
import json
from typing import Any

import httpx
from PIL import Image
import pytest
import pytest_asyncio
import websockets

from app.constants.browser import BROWSER_HOST_KEY_HEADER, BrowserEngine
from tests.integration.real.browser._stack.fixture_site import LOCAL_FIXTURE_HOST, FixtureSite
from tests.integration.real.browser._stack.processes import BrowserHost, browser_host
from tests.integration.real.browser._stack.stack import required_binary
from tests.integration.real.browser._stack.tls import issue

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="module")]

_KEY = "phone-test-key"
_FRAME_SECONDS = 15.0


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def host(tmp_path_factory: pytest.TempPathFactory) -> AsyncIterator[BrowserHost]:
    directory = tmp_path_factory.mktemp("live-view-phone")
    tls = issue(directory, LOCAL_FIXTURE_HOST)
    site = FixtureSite(host=LOCAL_FIXTURE_HOST)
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
    """Watch the stream, drawing each frame, until it shows the page at css drawn in pixels."""
    seen: list[tuple[object, object]] = []
    try:
        async with asyncio.timeout(_FRAME_SECONDS):
            while True:
                frame = json.loads(await live.recv())
                if frame["type"] != "frame":
                    continue
                await live.send(json.dumps({"type": "drawn", "seq": frame["seq"]}))
                size = Image.open(io.BytesIO(base64.b64decode(frame["data"]))).size
                seen.append(((frame["cssWidth"], frame["cssHeight"]), size))
                if seen[-1] == (css, pixels):
                    return
    except TimeoutError:
        raise AssertionError(f"never showed {css} drawn in {pixels}; showed {seen}") from None


@pytest.mark.regression
async def test_a_phone_sees_the_page_at_its_own_size_drawn_sharp_and_again_once_turned(
    host: BrowserHost,
) -> None:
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
                await _picture(live, (width, height), (width * 2, height * 2))
