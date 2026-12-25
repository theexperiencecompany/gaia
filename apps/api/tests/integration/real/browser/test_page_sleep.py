"""An unused session's pages stop running in real Chrome, unseen by the page and by every other session."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterator
import http.server
import json
import threading
from typing import override
from urllib.parse import urlsplit

import pytest

from app.browser_host import engine
from app.browser_host.cdp_mux import cdp_call
from app.browser_host.host import BrowserHost, HostSession
from app.browser_host.page_reads import photograph
from app.config.browser_host_settings import browser_host_settings
from app.constants.browser import BROWSER_SLEEP_LOADING_SECONDS, BrowserEngine
from tests.integration.real.browser._stack.stack import required_binary

_DEADLINE_SECONDS = BROWSER_SLEEP_LOADING_SECONDS + 10
_POLL_SECONDS = 0.1
_LATE_CHANGES = 14
#: Chrome resolves every name under localhost to this machine, so only the refusal can stop it.
_AD_HOST = "ads.localhost"
#: Counts its own ticks and every sign of being hidden or frozen.
_PAGE = b"""<!doctype html><title>ticking</title><iframe src="/frame"></iframe><script>
window.ticks = 0; window.signs = [];
setInterval(() => ticks++, 50);
for (const e of ['freeze', 'resume', 'visibilitychange'])
  document.addEventListener(e, () => signs.push(e));
addEventListener('blur', () => signs.push('blur'));
</script>"""


#: Two muted looping videos drawn from a canvas: one starts itself, the other waits for a click.
_VIDEOS = b"""<!doctype html><title>ticking</title><canvas id="c"></canvas>
<button style="position:fixed;left:0;top:0;width:200px;height:100px">play</button>
<video id="own" muted loop autoplay></video><video id="clicked" muted loop></video><script>
window.ticks = 0; window.started = 0;
const pen = c.getContext('2d'); setInterval(() => { ticks++; pen.fillRect(ticks % 300, 0, 9, 9); }, 50);
own.addEventListener('play', () => started++);
own.srcObject = clicked.srcObject = c.captureStream(20);
document.querySelector('button').onclick = () => clicked.play();
</script>"""


#: Changes itself, asking the network for nothing, well after the session has gone quiet.
_LATE = b"""<!doctype html><title>ticking</title><p>searching</p><script>
window.ticks = 0; setInterval(() => ticks++, 50);
window.search = n => setTimeout(() => document.querySelector('p').textContent = 'result ' + n, 750);
</script>"""


class _Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = {"/frame": b"<p>frame</p>", "/videos": _VIDEOS, "/late": _LATE}.get(self.path, _PAGE)
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    @override
    def log_message(self, format: str, *_: object) -> None:
        return


@pytest.fixture
def site() -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


@pytest.fixture
async def host(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[BrowserHost]:
    monkeypatch.setattr(browser_host_settings, "BROWSER_ENGINE", BrowserEngine.CHROMIUM)
    monkeypatch.setattr(
        browser_host_settings, "CHROMIUM_BIN", required_binary("CHROMIUM_BIN", "google-chrome")
    )
    monkeypatch.setattr(engine, "AD_HOSTS", (_AD_HOST,))
    running = BrowserHost(on_fatal=lambda: None)
    await running.start()
    yield running
    await running.stop()


async def _read(session: HostSession, expression: str) -> object:
    reply = await cdp_call(
        session.mux,
        "Runtime.evaluate",
        {"expression": expression, "returnByValue": True},
        session_id=session.page_session,
    )
    return reply["result"].get("value")


async def _until(what: str, met: Callable[[], Awaitable[bool]]) -> None:
    for _ in range(round(_DEADLINE_SECONDS / _POLL_SECONDS)):
        if await met():
            return
        await asyncio.sleep(_POLL_SECONDS)
    pytest.fail(f"never happened: {what}")


async def _open(host: BrowserHost, url: str) -> HostSession:
    session = await host.create_context(None)
    await cdp_call(session.mux, "Page.navigate", {"url": url}, session_id=session.page_session)

    async def ticking() -> bool:
        return await _read(session, "document.title === 'ticking' && ticks > 0") is True

    await _until("the page ran", ticking)
    return session


async def _until_asleep(session: HostSession) -> None:
    async def asleep() -> bool:
        return session.sleeper is not None and session.sleeper.asleep

    await _until("the page slept", asleep)


async def test_an_unused_page_stops_running_unseen_while_another_session_runs_on(
    host: BrowserHost, site: str
) -> None:
    sleeps, runs = await _open(host, site), await _open(host, site)
    host.note_cell(runs.session_id, _DEADLINE_SECONDS * 2)
    await _until_asleep(sleeps)

    assert sleeps.sleeper is not None
    stopped = list(sleeps.sleeper._stopped)
    assert stopped
    assert all(process.status() == "stopped" for process in stopped)
    before = await _read(runs, "ticks")
    assert isinstance(before, int)

    async def runs_on() -> bool:
        now = await _read(runs, "ticks")
        return isinstance(now, int) and now > before + 10

    await _until("the other session's page ran on", runs_on)
    assert sleeps.sleeper.asleep

    seen = await _read(
        sleeps, "JSON.stringify([signs, document.visibilityState, document.hasFocus()])"
    )
    assert json.loads(str(seen)) == [[], "visible", True]


async def test_a_sleeping_session_is_disposed_and_its_engine_stops_cleanly(
    host: BrowserHost, site: str
) -> None:
    disposed, left_asleep = await _open(host, site), await _open(host, site)
    await _until_asleep(disposed)
    await _until_asleep(left_asleep)

    await host.dispose_context(disposed.session_id)
    assert (await host.healthz()).ok
    assert left_asleep.sleeper is not None
    processes = list(left_asleep.sleeper._stopped)

    await host.stop()

    assert not any(process.is_running() for process in processes)


async def test_a_video_that_starts_itself_is_stopped_and_one_started_by_a_click_plays(
    host: BrowserHost, site: str
) -> None:
    session = await _open(host, f"{site}videos")

    async def stopped() -> bool:
        return await _read(session, "started > 0 && own.paused") is True

    await _until("the video that started itself was stopped", stopped)
    for kind in ("mousePressed", "mouseReleased"):
        await cdp_call(
            session.mux,
            "Input.dispatchMouseEvent",
            {"type": kind, "x": 50, "y": 50, "button": "left", "clickCount": 1},
            session_id=session.page_session,
        )

    async def plays() -> bool:
        return await _read(session, "!clicked.paused && clicked.currentTime > 0") is True

    await _until("the clicked video played", plays)
    assert await _read(session, "own.paused") is True


async def test_a_page_cannot_reach_an_ad_host_or_its_subdomains_but_reaches_its_own_site(
    host: BrowserHost, site: str
) -> None:
    session = await _open(host, site)
    port = urlsplit(site).port
    tried = {
        "own": f"{site}frame",
        "ad": f"http://{_AD_HOST}:{port}/",
        "sub": f"http://cdn.{_AD_HOST}:{port}/",
    }
    await _read(
        session,
        f"window.reached = {{}}; for (const [name, url] of Object.entries({json.dumps(tried)}))"
        " fetch(url, {mode: 'no-cors'}).then(() => reached[name] = true, () => reached[name] = false)",
    )

    async def answered() -> bool:
        return await _read(session, "Object.keys(reached).length") == len(tried)

    await _until("every request was answered", answered)
    reached = json.loads(str(await _read(session, "JSON.stringify(reached)")))
    assert reached == {"own": True, "ad": False, "sub": False}


async def test_a_change_the_page_had_due_while_it_slept_is_there_on_the_next_read(
    host: BrowserHost, site: str
) -> None:
    """Repeated: a read that raced the page's own timers lost to them one time in four."""
    session = await _open(host, f"{site}late")
    for n in range(_LATE_CHANGES):
        await _read(session, f"search({n})")
        await _until_asleep(session)
        await asyncio.sleep(0.4)

        assert await _read(session, "document.querySelector('p').textContent") == f"result {n}"


async def test_checking_on_a_sleeping_session_names_its_page_without_waking_it(
    host: BrowserHost, site: str
) -> None:
    session = await _open(host, site)
    await _until_asleep(session)
    assert session.sleeper is not None
    uses = session.sleeper._uses

    info = await host.session_info(session.session_id)
    listed = await cdp_call(session.mux, "Target.getTargets")

    assert (info.live, info.url, info.title) == (True, site, "ticking")
    assert site in [target["url"] for target in listed["targetInfos"]]
    assert session.sleeper.asleep
    assert session.sleeper._uses == uses


async def test_a_page_already_photographed_sleeps_through_the_next_photo_until_it_is_acted_on(
    host: BrowserHost, site: str
) -> None:
    session = await _open(host, site)
    await _until_asleep(session)
    first = await photograph(host, session)
    await _until_asleep(session)
    assert session.sleeper is not None
    uses = session.sleeper._uses

    assert await photograph(host, session) == first
    assert session.sleeper.asleep
    assert session.sleeper._uses == uses

    await _read(session, "document.body.style.background = 'red'")
    await _until_asleep(session)

    assert await photograph(host, session) != first
