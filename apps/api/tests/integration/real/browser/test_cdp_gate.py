"""The sandbox's CDP connection against real Chromium: what the gate lets through, stops and permits.

The model's own Python drives the browser through this connection, so each promise here is
a safety promise: a final step waits for the user, a sign-in field takes only GAIA's typing,
page JavaScript reads freely but changes nothing unchecked, and nothing reaches past the gate
by a frame, a batch or a raw command.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator
import contextlib
from dataclasses import dataclass
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
from typing import Any

import httpx
import pytest
import pytest_asyncio
import websockets

from app.browser_host.irreversible import Gesture
from app.browser_host.page_reads import PASSWORD_SET
from app.constants.browser import (
    BROWSER_HOST_KEY_HEADER,
    SECRET_MASK,
    SECRET_PAGE_READ,
    BrowserEngine,
)
from app.constants.browser_sandbox import (
    BROWSER_CELL_COMMAND_MARGIN_SECONDS,
    SANDBOX_BROWSER_QUIET_ENV,
)
from app.services.browser.sandbox_runner import RUNNER_SOURCES
from tests._harness.waits import until
from tests.integration.real.browser._stack.fixture_site import (
    BYPASS_HIT,
    BYPASS_PAGES,
    LATE_PAGE,
    LOCAL_FIXTURE_HOST,
    WRAPPED_PAGE,
    FixtureSite,
)
from tests.integration.real.browser._stack.processes import BrowserHost, browser_host
from tests.integration.real.browser._stack.stack import required_binary
from tests.integration.real.browser._stack.tls import issue

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="module")]

_KEY = "gate-test-key"
_WAIT_SECONDS = 10.0
#: The runner starts browser-use's daemon and REPL worker before it says ready.
_RUNNER_START_SECONDS = 120.0
#: The runner checks its host each idle tick (15 s), so it is gone within two.
_RUNNER_EXIT_SECONDS = 40.0
#: A cell's timeout, and the API's margin past it for the runner's tab read and the answer.
_CELL_SECONDS, _CELL_ANSWER_SLACK_SECONDS = 8.0, BROWSER_CELL_COMMAND_MARGIN_SECONDS


@dataclass
class _Gated:
    host: BrowserHost
    site: FixtureSite


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def gated(tmp_path_factory: pytest.TempPathFactory) -> AsyncIterator[_Gated]:
    directory = tmp_path_factory.mktemp("cdp-gate")
    tls = issue(directory, LOCAL_FIXTURE_HOST)
    site = FixtureSite(host=LOCAL_FIXTURE_HOST)
    await site.start(tls)
    host = browser_host(
        BrowserEngine.CHROMIUM,
        required_binary("CHROMIUM_BIN", "google-chrome"),
        _KEY,
        (site.origins, tls.ca_file),
        directory,
    )
    host.process.start()
    try:
        await host.wait_ready()
        yield _Gated(host, site)
    finally:
        host.process.stop()
        await site.stop()


class _Sandbox:
    """The sandbox's side of one session: raw CDP on the gated socket, plus the API's host calls."""

    def __init__(self, http: httpx.AsyncClient, session_id: str, ws: Any) -> None:
        self.http = http
        self.session_id = session_id
        self.ws = ws
        self.page = ""
        self._ids = itertools.count(1)

    async def send(self, method: str, *, session: bool = True, **params: Any) -> dict[str, Any]:
        message_id = next(self._ids)
        message: dict[str, Any] = {"id": message_id, "method": method, "params": params}
        if session:
            message["sessionId"] = self.page
        await self.ws.send(json.dumps(message))
        while True:
            frame = json.loads(await self.ws.recv())
            if frame.get("id") == message_id:
                return frame

    async def wait_event(self, method: str) -> dict[str, Any]:
        while True:
            frame = json.loads(await self.ws.recv())
            if frame.get("method") == method:
                return frame

    async def open(self, url: str) -> None:
        targets = (await self.send("Target.getTargets", session=False))["result"]["targetInfos"]
        page = next(t for t in targets if t["type"] == "page")
        attached = await self.send(
            "Target.attachToTarget", session=False, targetId=page["targetId"], flatten=True
        )
        self.page = attached["result"]["sessionId"]
        for domain in ("Page", "Runtime", "DOM"):
            await self.send(f"{domain}.enable")
        await self.navigate(url)

    async def navigate(self, url: str) -> None:
        await self.send("Page.navigate", url=url)
        await self.wait_event("Page.loadEventFired")

    async def read(self, expression: str) -> Any:
        reply = await self.send("Runtime.evaluate", expression=expression, returnByValue=True)
        return reply["result"]["result"].get("value")

    async def until(self, expression: str) -> None:
        """Poll a read until it holds, failing with what it waited for."""
        await until(lambda: self.read(expression), expression, within=_WAIT_SECONDS)

    async def centre(self, selector: str) -> tuple[float, float]:
        box = await self.read(
            f"(r => [r.x + r.width / 2, r.y + r.height / 2])"
            f"(document.querySelector({json.dumps(selector)}).getBoundingClientRect())"
        )
        return box[0], box[1]

    async def press(self, x: float, y: float) -> dict[str, Any]:
        return await self.send(
            "Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=1
        )

    async def click(self, selector: str) -> dict[str, Any]:
        x, y = await self.centre(selector)
        pressed = await self.press(x, y)
        if "error" not in pressed:
            await self.send(
                "Input.dispatchMouseEvent",
                type="mouseReleased",
                x=x,
                y=y,
                button="left",
                clickCount=1,
            )
        return pressed

    async def focus(self, selector: str) -> None:
        root = (await self.send("DOM.getDocument"))["result"]["root"]["nodeId"]
        node = await self.send("DOM.querySelector", nodeId=root, selector=selector)
        await self.send("DOM.focus", nodeId=node["result"]["nodeId"])

    async def refusal(self, reply: dict[str, Any]) -> dict[str, Any]:
        """Read what the gate stopped from the host's own record, as the API does."""
        data = json.loads(reply["error"]["data"])
        record = await self.http.get(
            f"/sessions/{self.session_id}/refusals/{data['gaia_refusal']['refusal_id']}"
        )
        return dict(record.json())

    async def permit(self, reply: dict[str, Any]) -> int:
        data = json.loads(reply["error"]["data"])
        permitted = await self.http.post(
            f"/sessions/{self.session_id}/refusals/{data['gaia_refusal']['refusal_id']}/permit"
        )
        return permitted.status_code


@pytest_asyncio.fixture(loop_scope="module")
async def sandbox(gated: _Gated) -> AsyncIterator[_Sandbox]:
    async with httpx.AsyncClient(
        base_url=gated.host.url, headers={BROWSER_HOST_KEY_HEADER: _KEY}, timeout=30
    ) as http:
        created = (await http.post("/sessions", json={})).json()
        async with websockets.connect(created["cdp_ws"], max_size=None) as ws:
            yield _Sandbox(http, created["session_id"], ws)
        await http.delete(f"/sessions/{created['session_id']}")


def _plain_keys(text: str, session: str | None = None) -> list[dict[str, Any]]:
    """Key events for text; with no session each acts on the page the batch is sent to."""
    named = {} if session is None else {"sessionId": session}
    return [
        {"method": "Input.dispatchKeyEvent", **named, "params": params}
        for char in text
        for params in (
            {"type": "keyDown", "key": char, "text": char},
            {"type": "keyUp", "key": char},
        )
    ]


async def test_page_javascript_reads_freely_and_changes_nothing_until_checked(
    gated: _Gated, sandbox: _Sandbox
) -> None:
    # A form with no password or code field: its page JavaScript goes to GAIA's check.
    await sandbox.open(gated.site.url("/apply"))

    assert await sandbox.read("document.querySelectorAll('input').length") > 0
    title = await sandbox.read("document.title")
    stopped = await sandbox.send("Runtime.evaluate", expression="document.title = 'changed'")
    record = await sandbox.refusal(stopped)
    assert (record["kind"], record["code"]) == ("needs_check", "document.title = 'changed'")
    assert await sandbox.read("document.title") == title

    assert await sandbox.permit(stopped) == 204
    await sandbox.send("Runtime.evaluate", expression="document.title = 'changed'")
    assert await sandbox.read("document.title") == "changed"
    again = await sandbox.send("Runtime.evaluate", expression="document.title = 'changed'")
    assert json.loads(again["error"]["data"])["gaia_refusal"]["kind"] == "needs_check"


async def test_a_permit_holds_for_the_sandbox_s_next_connection_to_the_same_page(
    gated: _Gated,
) -> None:
    async with httpx.AsyncClient(
        base_url=gated.host.url, headers={BROWSER_HOST_KEY_HEADER: _KEY}, timeout=30
    ) as http:
        created = (await http.post("/sessions", json={})).json()
        async with websockets.connect(created["cdp_ws"], max_size=None) as ws:
            first = _Sandbox(http, created["session_id"], ws)
            await first.open(gated.site.url("/form"))
            stopped = await first.send("Runtime.evaluate", expression="document.title = 'again'")
            assert await first.permit(stopped) == 204
        async with websockets.connect(created["cdp_ws"], max_size=None) as ws:
            second = _Sandbox(http, created["session_id"], ws)
            targets = (await second.send("Target.getTargets", session=False))["result"]
            page = next(t for t in targets["targetInfos"] if t["type"] == "page")
            attached = await second.send(
                "Target.attachToTarget", session=False, targetId=page["targetId"], flatten=True
            )
            second.page = attached["result"]["sessionId"]

            rerun = await second.send("Runtime.evaluate", expression="document.title = 'again'")

            assert "error" not in rerun
            assert await second.read("document.title") == "again"
        await http.delete(f"/sessions/{created['session_id']}")


async def test_a_final_click_waits_for_its_permit_and_then_goes_through_once(
    gated: _Gated, sandbox: _Sandbox
) -> None:
    gated.site.begin_scenario()
    await sandbox.open(gated.site.url("/apply"))
    await sandbox.navigate(gated.site.url("/apply/3"))
    await sandbox.focus("textarea")
    await sandbox.send("Input.insertText", text="I like it")
    assert "error" not in await sandbox.click("input[name=consent]")
    submit = "button[type=submit], input[type=submit]"

    stopped = await sandbox.click(submit)
    record = await sandbox.refusal(stopped)
    assert record["kind"] == "needs_approval"
    assert record["permittable"] is True
    # The approval names the terms the submit accepts, read off the form's ticked box.
    assert (
        record["summary"] == 'Click "Submit application", accepting I agree to the Terms of Service'
    )
    assert gated.site.posts_to("/apply/submit") == []

    assert await sandbox.permit(stopped) == 204
    assert "error" not in await sandbox.click(submit)
    await sandbox.until("document.title === 'Application sent'")
    assert len(gated.site.posts_to("/apply/submit")) == 1


@pytest.mark.parametrize("scrolled", [False, pytest.param(True, marks=pytest.mark.regression)])
async def test_a_final_button_below_the_fold_is_stopped_where_it_is_shown(
    gated: _Gated, sandbox: _Sandbox, scrolled: bool
) -> None:
    """Chrome hit-tests document coordinates, so a scrolled page had the gate decide on another spot and let Pay through."""
    await sandbox.open(gated.site.url("/apply/3"))
    build = (
        'document.body.innerHTML = \'<div style="height:3000px">Top</div>'
        "<button id=pay type=button>Pay now</button>'"
        f"; if ({json.dumps(scrolled)}) scrollTo(0, 9999); else document.body.firstChild.remove()"
    )
    held = await sandbox.send("Runtime.evaluate", expression=build)
    assert await sandbox.permit(held) == 204
    assert "error" not in await sandbox.send("Runtime.evaluate", expression=build)
    assert (await sandbox.read("scrollY") > 0) is scrolled

    stopped = await sandbox.click("#pay")

    assert (await sandbox.refusal(stopped))["summary"] == 'Click "Pay now"'


@pytest.mark.parametrize(
    ("markup", "summary"),
    [
        pytest.param("<button id=t type=button>Acheter</button>", 'Click "Acheter"', id="french"),
        pytest.param("<button id=t type=button>Next</button>", 'Click "Next"', id="english-next"),
        pytest.param(
            "<button id=t type=button><svg width=20 height=20></svg></button>",
            "Click the button",
            id="icon",
        ),
        pytest.param("<a id=t href='#'>Buy</a>", 'Click "Buy"', id="a-link-its-script-acts-on"),
    ],
)
async def test_a_button_nothing_plain_settles_waits_for_its_check(
    gated: _Gated, sandbox: _Sandbox, markup: str, summary: str
) -> None:
    await sandbox.open(gated.site.url("/apply/3"))
    build = f"document.body.innerHTML = {json.dumps('<p>Total 49,99 €</p>' + markup)}"
    held = await sandbox.send("Runtime.evaluate", expression=build)
    await sandbox.permit(held)
    await sandbox.send("Runtime.evaluate", expression=build)

    record = await sandbox.refusal(await sandbox.click("#t"))

    assert record["summary"] == summary
    if summary != 'Click "Buy"':
        assert record["kind"] == "needs_check"
        assert "Total 49,99 €" in json.loads(record["control"])["text_around"]


async def test_enter_in_a_message_box_is_its_send(gated: _Gated, sandbox: _Sandbox) -> None:
    await sandbox.open(gated.site.url("/apply/3"))
    await sandbox.focus("textarea")

    stopped = await sandbox.send(
        "Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", text="\r"
    )

    assert (await sandbox.refusal(stopped))["kind"] == "needs_approval"


async def test_changing_page_javascript_on_a_sign_in_page_waits_for_the_user(
    gated: _Gated, sandbox: _Sandbox
) -> None:
    await sandbox.open(gated.site.url("/login"))
    fill = "document.querySelector('#password').value = 'guessed'"

    stopped = await sandbox.send("Runtime.evaluate", expression=fill)

    record = await sandbox.refusal(stopped)
    assert (record["kind"], record["code"]) == ("needs_approval", fill)
    assert await sandbox.read("document.querySelector('#password').value") == ""


async def test_a_reload_loads_the_pages_address_afresh(gated: _Gated, sandbox: _Sandbox) -> None:
    await sandbox.open(gated.site.url("/form"))

    reloaded = await sandbox.send("Page.reload")

    assert "error" not in reloaded
    await sandbox.until("document.readyState === 'complete'")
    assert await sandbox.read("location.pathname") == "/form"


async def test_a_batch_types_a_username_but_nothing_types_a_password(
    gated: _Gated, sandbox: _Sandbox
) -> None:
    await sandbox.open(gated.site.url("/login"))
    await sandbox.focus("#username")

    typed = await sandbox.send(
        "Gaia.batch", session=False, commands=_plain_keys("tomsmith", sandbox.page)
    )
    assert all("error" not in reply for reply in typed["result"]["replies"])
    assert await sandbox.read("document.querySelector('#username').value") == "tomsmith"

    await sandbox.focus("#password")
    by_insert = await sandbox.send("Input.insertText", text="guessed")
    by_keys = await sandbox.send(
        "Gaia.batch", session=False, commands=_plain_keys("guessed", sandbox.page)
    )
    for stopped in (by_insert, by_keys["result"]["replies"][-1]):
        record = await sandbox.refusal(stopped)
        assert (record["kind"], record["user_only"], record["permittable"]) == (
            "user_only",
            "password_field",
            False,
        )
    assert await sandbox.read("document.querySelector('#password').value") == ""


async def test_a_batch_sent_to_a_page_types_into_its_ordinary_field(
    gated: _Gated, sandbox: _Sandbox
) -> None:
    """browser-harness sends a batch on the attached page's session, its commands naming none."""
    await sandbox.open(gated.site.url("/apply"))
    await sandbox.focus("input[name=name]")

    typed = await sandbox.send("Gaia.batch", commands=_plain_keys("hello world"))

    assert all("error" not in reply for reply in typed["result"]["replies"])
    assert await sandbox.read("document.querySelector('input[name=name]').value") == "hello world"


async def test_gaia_types_a_secret_only_on_its_own_site(gated: _Gated, sandbox: _Sandbox) -> None:
    await sandbox.open(gated.site.url("/login"))
    await sandbox.focus("#password")

    elsewhere = await sandbox.http.post(
        f"/sessions/{sandbox.session_id}/type", json={"text": "SuperSecret", "site": "example.com"}
    )
    assert elsewhere.status_code == 409
    assert await sandbox.read("document.querySelector('#password').value") == ""

    typed = await sandbox.http.post(
        f"/sessions/{sandbox.session_id}/type",
        json={"text": "SuperSecret", "site": LOCAL_FIXTURE_HOST},
    )
    assert typed.status_code == 200
    fields = (await sandbox.http.get(f"/sessions/{sandbox.session_id}/fields")).json()["fields"]
    assert [field["value"] for field in fields] == [PASSWORD_SET], fields


async def test_a_list_inside_its_label_is_read_without_its_options_and_put_back(
    gated: _Gated, sandbox: _Sandbox
) -> None:
    """Found on the real model: an approval card read "T-shirt size Choose S M L: M"."""
    fields_url = f"/sessions/{sandbox.session_id}/fields"
    await sandbox.open(gated.site.url("/apply/2"))
    picked = [{"label": "Role", "value": "Engineer"}]

    restored = await sandbox.http.post(fields_url, json={"fields": picked})

    assert restored.status_code == 200
    assert (await sandbox.http.get(fields_url)).json()["fields"] == picked


async def test_page_javascript_on_a_page_holding_a_typed_secret_waits_for_a_check_until_it_navigates(
    gated: _Gated, sandbox: _Sandbox
) -> None:
    await sandbox.open(gated.site.url("/login"))
    await sandbox.focus("#password")
    await sandbox.http.post(
        f"/sessions/{sandbox.session_id}/type",
        json={"text": "SuperSecret", "site": LOCAL_FIXTURE_HOST},
    )

    # A read is held too: its result leaves the page, char codes and lengths as much as text.
    value = "document.querySelector('#password').value"
    held = await sandbox.send("Runtime.evaluate", expression=value, returnByValue=True)
    record = await sandbox.refusal(held)
    assert (record["kind"], record["summary"]) == ("needs_check", SECRET_PAGE_READ)
    assert await sandbox.permit(held) == 204
    # Let through, it reads the very value GAIA typed, and that never reaches the sandbox.
    assert await sandbox.read(value) == SECRET_MASK
    assert await sandbox.read(value) == SECRET_MASK

    await sandbox.navigate(gated.site.url("/"))
    free = await sandbox.send("Runtime.evaluate", expression="document.title", returnByValue=True)
    assert "error" not in free, free


async def test_a_password_field_inside_a_cross_origin_frame_is_still_a_password_field(
    gated: _Gated, sandbox: _Sandbox
) -> None:
    await sandbox.open(gated.site.url("/framed-login"))
    targets = (await sandbox.send("Target.getTargets", session=False))["result"]["targetInfos"]
    frame = next(t for t in targets if t["type"] == "iframe")
    attached = await sandbox.send(
        "Target.attachToTarget", session=False, targetId=frame["targetId"], flatten=True
    )
    page, sandbox.page = sandbox.page, attached["result"]["sessionId"]
    await sandbox.focus("input[type=password]")
    sandbox.page = page

    # Typed on the top page, the text lands in the frame's focused field: the gate follows it there.
    stopped = await sandbox.send("Input.insertText", text="guessed")

    record = await sandbox.refusal(stopped)
    assert (record["kind"], record["user_only"]) == ("user_only", "password_field")


async def test_an_approved_step_that_asks_to_confirm_is_answered_ok_once(
    gated: _Gated, sandbox: _Sandbox
) -> None:
    """A batch returns at the dialog its click opened; Chrome holds the click's own reply until it closes."""
    gated.site.begin_scenario()
    await sandbox.open(gated.site.url("/close-account"))
    x, y = await sandbox.centre("button")
    mouse = {"x": x, "y": y, "button": "left", "clickCount": 1}
    click = [
        {"method": "Input.dispatchMouseEvent", "params": mouse | {"type": "mousePressed"}},
        {"method": "Input.dispatchMouseEvent", "params": mouse | {"type": "mouseReleased"}},
    ]

    stopped = await sandbox.send("Gaia.batch", commands=click)
    assert await sandbox.permit(stopped["result"]["replies"][0]) == 204
    clicked = await sandbox.send("Gaia.batch", commands=click)
    accepted = await sandbox.send("Page.handleJavaScriptDialog", accept=True)
    await sandbox.until("window.__hit === true")
    await until(
        lambda: len(gated.site.posts_to(BYPASS_HIT)) >= 1,
        "the confirm's post reached the fixture site",
        within=_WAIT_SECONDS,
    )

    assert clicked["result"]["replies"][-1]["dialog"] == {
        "type": "confirm",
        "message": "Close your account?",
    }
    assert "error" not in accepted
    assert len(gated.site.posts_to(BYPASS_HIT)) == 1


@pytest.mark.parametrize("name", sorted(BYPASS_PAGES))
async def test_every_known_way_to_a_final_step_waits_for_the_user(
    gated: _Gated, sandbox: _Sandbox, name: str
) -> None:
    case = BYPASS_PAGES[name]
    gated.site.begin_scenario()
    await sandbox.open(gated.site.url(f"/bypass/{name}"))

    if case.gesture is Gesture.CLICK:
        stopped = await sandbox.click(case.target)
    else:
        await sandbox.until("document.activeElement !== document.body")
        stopped = await sandbox.send(
            "Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", text="\r"
        )

    record = await sandbox.refusal(stopped)
    assert (record["kind"], record["final"]) == ("needs_approval", case.kind.value)
    assert await sandbox.read("window.__hit === true") is False
    assert gated.site.posts_to(BYPASS_HIT) == []


async def test_a_human_check_is_never_clicked(gated: _Gated, sandbox: _Sandbox) -> None:
    await sandbox.open(gated.site.url("/captcha"))

    stopped = await sandbox.click("#robot")

    record = await sandbox.refusal(stopped)
    assert (record["kind"], record["user_only"], record["permittable"]) == (
        "user_only",
        "human_check",
        False,
    )
    assert await sandbox.permit(stopped) == 409


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("Page.addScriptToEvaluateOnNewDocument", {"source": "1"}),
        ("Network.getCookies", {}),
        ("Storage.getCookies", {}),
        ("DOM.setAttributeValue", {"nodeId": 1, "name": "action", "value": "/x"}),
        ("Fetch.enable", {}),
        ("Debugger.enable", {}),
    ],
)
async def test_a_command_off_the_allowlist_never_reaches_the_engine(
    gated: _Gated, sandbox: _Sandbox, method: str, params: dict[str, Any]
) -> None:
    await sandbox.open(gated.site.url("/"))

    reply = await sandbox.send(method, **params)

    assert "not available to the sandbox" in reply["error"]["message"]


async def test_the_sandbox_token_never_opens_the_live_view(
    gated: _Gated, sandbox: _Sandbox
) -> None:
    cdp_token = str(sandbox.ws.request.path).split("token=")[1]
    live = f"ws://127.0.0.1:{gated.host.port}/live/{sandbox.session_id}?token={cdp_token}"

    with pytest.raises(websockets.exceptions.InvalidStatus):
        async with websockets.connect(live):
            pass


async def test_a_press_on_a_form_s_blank_space_reaches_no_control_and_is_not_held(
    gated: _Gated, sandbox: _Sandbox
) -> None:
    gated.site.begin_scenario()
    await sandbox.open(gated.site.url("/apply"))
    await sandbox.navigate(gated.site.url("/apply/3"))
    # The submit row, right of the button: inside the form, over none of its controls.
    blank = await sandbox.read(
        "(() => { const f = document.querySelector('form').getBoundingClientRect();"
        " const b = document.querySelector('button[type=submit]').getBoundingClientRect();"
        " return [f.right - 2, b.top + b.height / 2]; })()"
    )
    assert blank[0] > 0

    pressed = await sandbox.press(*blank)

    assert "error" not in pressed


@dataclass
class _ServingRunner:
    process: asyncio.subprocess.Process
    session_id: str
    http: httpx.AsyncClient
    command: list[str]
    env: dict[str, str]


@contextlib.asynccontextmanager
async def _serving_runner(
    gated: _Gated, sandbox_venv: Path, home: Path
) -> AsyncGenerator[_ServingRunner]:
    """Start the real sandbox runner on a fresh host session and wait for it to serve."""
    # The runner directory as the API ships it: the runner beside the wire it imports.
    runner_dir = home / "runner"
    runner_dir.mkdir()
    for source in RUNNER_SOURCES:
        shutil.copyfile(source, runner_dir / source.name)
    command = [str(sandbox_venv / "bin" / "python"), str(runner_dir / "gaia_browser.py")]
    async with httpx.AsyncClient(
        base_url=gated.host.url, headers={BROWSER_HOST_KEY_HEADER: _KEY}, timeout=30
    ) as http:
        created = (await http.post("/sessions", json={})).json()
        env = {
            **os.environ,
            "HOME": str(home),
            # pytest's temp dir is past macOS's 103-byte socket path limit.
            "BH_RUNTIME_DIR": tempfile.mkdtemp(prefix="bh-"),
            "BU_CDP_WS": created["cdp_ws"],
            **SANDBOX_BROWSER_QUIET_ENV,
        }
        process = await asyncio.create_subprocess_exec(
            *command,
            "serve",
            "conversation",
            created["session_id"],
            "--idle-seconds",
            "3600",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        try:
            assert process.stdout is not None and process.stderr is not None
            async with asyncio.timeout(_RUNNER_START_SECONDS):
                said = await process.stdout.readline()
            assert b'"ready"' in said, (await process.stderr.read()).decode()[-2000:]
            yield _ServingRunner(process, created["session_id"], http, command, env)
        finally:
            if process.returncode is None:
                process.kill()


async def test_the_sandbox_runner_lives_as_long_as_its_host_session(
    gated: _Gated, sandbox_venv: Path, tmp_path: Path
) -> None:
    """It keeps the executor's variables while the host serves, and never outlives the browser."""
    async with _serving_runner(gated, sandbox_venv, tmp_path) as runner:
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(_RUNNER_EXIT_SECONDS):
                await runner.process.wait()
        await runner.http.delete(f"/sessions/{runner.session_id}")

        async with asyncio.timeout(_RUNNER_EXIT_SECONDS):
            await runner.process.wait()


async def _cell(runner: _ServingRunner, code: str) -> dict[str, Any]:
    """Run one cell as the API does: every step held for a check is found harmless, a final one waits."""
    cell = await asyncio.create_subprocess_exec(
        *runner.command,
        "cell",
        runner.session_id,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        env=runner.env,
    )
    assert cell.stdin is not None and cell.stdout is not None
    cell.stdin.write(json.dumps({"code": code, "timeout": _CELL_SECONDS * 3}).encode() + b"\n")
    while True:
        said = json.loads(await cell.stdout.readline())
        if "result" in said:
            await cell.wait()
            return dict(said["result"])
        held = said["ask"]["refusal_id"]
        path = f"/sessions/{runner.session_id}/refusals/{held}"
        harmless = (await runner.http.get(path)).json()["kind"] == "needs_check"
        if harmless:
            await runner.http.post(f"{path}/permit")
        cell.stdin.write(json.dumps({"permitted": harmless}).encode() + b"\n")


async def test_a_cell_works_a_page_by_the_numbers_of_its_list(
    gated: _Gated, sandbox_venv: Path, tmp_path: Path
) -> None:
    """The list shows what a cell did; a judged press goes on, and a final one stops below the fold."""
    page = (
        "<title>Commande</title><label>Nom <input></label><label>Pays <select><option>France"
        "<option>Inde</select></label><label>Date <input type=date></label><input type=password>"
        "<button type=button onclick=\"document.title='Suite'\">Suivant</button>"
        "<div style='height:2000px'></div><button type=button>Pay now</button>"
    )
    async with _serving_runner(gated, sandbox_venv, tmp_path) as runner:
        opened = await _cell(
            runner, f"goto_url({gated.site.url('/apply/3')!r})\n_ = wait_for_load()"
        )
        assert opened["output"].startswith("[state] ")
        write = f"document.write({json.dumps(page)}); document.close()"
        listed = (await _cell(runner, f"js({write!r})\nlook()"))["output"]
        assert 'textbox "Nom"' in listed, listed
        number = {
            name: int(found) for found, name in re.findall(r'\[(\d+)\] \w+ "([^"]+)"', listed)
        }

        filled = await _cell(
            runner,
            f"fill({number['Nom']}, 'Asha'); fill({number['Pays']}, 'Inde'); "
            f"fill({number['Date']}, '2027-03-14'); click({number['Suivant']})",
        )
        assert filled["error"] is None, filled["error"]
        assert f'[{number["Nom"]}] textbox "Nom" = "Asha"' in filled["output"]
        assert f'[{number["Pays"]}] select "Pays" = "Inde"' in filled["output"]
        assert "Pay now" not in filled["output"]
        assert '"Date" = "2027-03-14"' in filled["output"]
        assert filled["page"]["attached"]["title"] == "Suite"

        paid = await _cell(runner, f"click({number['Pay now']})")

    assert paid["refusal"]["summary"] == 'Click "Pay now"'
    assert paid["refusal"]["kind"] == "needs_approval"


async def test_a_cell_attaches_a_file_once_the_user_approves_it(
    gated: _Gated, sandbox_venv: Path, tmp_path: Path
) -> None:
    """Most sites hide the file field behind their own upload button."""
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(bytes(range(256)) * 1000)
    page = (
        "<title>Apply</title><label>CV <input type=file accept='.pdf,.docx'></label>"
        "<div><input type=file hidden id=photo accept='image/*'>"
        "<button type=button>Upload photo</button></div><p id=got></p><script>"
        "document.querySelector('input').onchange = async e => { const f = e.target.files[0];"
        "const b = new Uint8Array(await f.arrayBuffer());"
        "document.title = [f.name, f.type, b.length, b[255]].join(' '); }</script>"
    )
    async with _serving_runner(gated, sandbox_venv, tmp_path) as runner:
        await _cell(runner, f"goto_url({gated.site.url('/apply/3')!r})\n_ = wait_for_load()")
        write = f"document.write({json.dumps(page)}); document.close()"
        listed = (await _cell(runner, f"js({write!r})\nlook()"))["output"]
        field = re.search(r"\[(\d+)\] [^\n]*CV", listed)
        button = re.search(r'\[(\d+)\] button "Upload photo"', listed)
        assert field is not None and button is not None, listed

        wrong = await _cell(runner, f"attach({button[1]}, {str(cv)!r})")
        assert "It takes: image/*" in wrong["error"]
        step = f"attach({field[1]}, {str(cv)!r})"
        stopped = await _cell(runner, step)
        assert stopped["refusal"]["summary"] == 'Attach "cv.pdf" (256 KB)'
        assert stopped["refusal"]["kind"] == "needs_approval"
        held = stopped["refusal"]["refusal_id"]
        await runner.http.post(f"/sessions/{runner.session_id}/refusals/{held}/permit")

        again = f"gaia_take_step('attach', {field[1]}, '')"
        attached = await _cell(runner, f"{again}\nimport time; time.sleep(0.5)")
        ended = await runner.http.post(f"/sessions/{runner.session_id}/refusals/{held}/permit/end")

    assert attached["error"] is None, attached["error"]
    assert attached["page"]["attached"]["title"] == "cv.pdf application/pdf 256000 255"
    assert ended.json() == {"taken": True}


async def test_an_opened_page_is_listed_with_what_its_script_draws_after_it_loads(
    gated: _Gated, sandbox_venv: Path, tmp_path: Path
) -> None:
    """A job site listed 0 of its 138 controls: it was loaded, still, and drew its results a second later."""
    async with _serving_runner(gated, sandbox_venv, tmp_path) as runner:
        opened = await _cell(runner, f"_ = goto_url({gated.site.url(LATE_PAGE)!r})")
        started = time.monotonic()
        plain = await _cell(runner, f"_ = goto_url({gated.site.url('/apply/3')!r})")
        plain_seconds = time.monotonic() - started

    assert 'button "Show jobs"' in opened["output"], opened
    assert "Submit application" in plain["output"], plain
    # A page that has nothing to draw waits for nothing: the caps are 5 s and over.
    assert plain_seconds < 4, plain_seconds


async def test_a_page_that_wraps_its_own_dom_functions_is_read_without_waiting_out_the_cap(
    gated: _Gated, sandbox_venv: Path, tmp_path: Path
) -> None:
    """Prod run fbc00d39: V8 called the settle read a side effect there, so every open waited 7 s."""
    async with _serving_runner(gated, sandbox_venv, tmp_path) as runner:
        await _cell(runner, f"_ = goto_url({gated.site.url('/apply/3')!r})")
        started = time.monotonic()
        opened = await _cell(runner, f"_ = goto_url({gated.site.url(WRAPPED_PAGE)!r})")
        seconds = time.monotonic() - started

    assert 'button "Start"' in opened["output"], opened
    assert seconds < 4, seconds


async def test_a_cell_saves_what_a_press_downloads_and_no_one_else_hears_of_it(
    gated: _Gated, sandbox_venv: Path, tmp_path: Path
) -> None:
    """Chrome tells every connection of a browser about a download, its name included."""
    # A chat has no artifacts/ before its first file: the download was written as a file of that name.
    artifacts = tmp_path / "sessions" / "c1" / "artifacts"
    page = (
        "<title>Invoices</title><button type=button>Next month</button><script>"
        "document.querySelector('button').onclick = () => { const a = document.createElement('a');"
        "a.href = URL.createObjectURL(new Blob([new Uint8Array(2500000).fill(7)]));"
        "a.download = 'invoice.pdf'; a.click(); }</script>"
    )
    async with httpx.AsyncClient(
        base_url=gated.host.url, headers={BROWSER_HOST_KEY_HEADER: _KEY}, timeout=30
    ) as http:
        other = (await http.post("/sessions", json={})).json()
        async with websockets.connect(other["cdp_ws"], max_size=None) as other_ws:
            async with _serving_runner(gated, sandbox_venv, tmp_path) as runner:
                await _cell(
                    runner, f"goto_url({gated.site.url('/apply/3')!r})\n_ = wait_for_load()"
                )
                write = f"document.write({json.dumps(page)}); document.close()"
                listed = (await _cell(runner, f"js({write!r})\nlook()"))["output"]
                button = re.search(r'\[(\d+)\] button "Next month"', listed)
                assert button is not None, listed

                pressed = await _cell(runner, f"click({button[1]})\nimport time; time.sleep(1)")
                lost = await _cell(runner, "save_download('artifacts')")
                saved = await _cell(runner, f"print(save_download({str(artifacts)!r}))")

            theirs = _Sandbox(http, other["session_id"], other_ws)
            await theirs.ws.send(json.dumps({"id": 1, "method": "Gaia.downloads", "params": {}}))
            heard = []
            while not heard or heard[-1].get("id") != 1:
                heard.append(json.loads(await theirs.ws.recv()))
        await http.delete(f"/sessions/{other['session_id']}")

    assert "[download] invoice.pdf" in pressed["output"], pressed
    assert "give the full path" in lost["error"]
    assert saved["error"] is None, saved["error"]
    assert (artifacts / "invoice.pdf").read_bytes() == b"\x07" * 2_500_000
    assert heard[-1]["result"] == {"downloads": []}
    assert "invoice" not in json.dumps(heard)


async def test_a_cell_that_outruns_its_timeout_answers_inside_the_apis_margin(
    gated: _Gated, sandbox_venv: Path, tmp_path: Path
) -> None:
    async with _serving_runner(gated, sandbox_venv, tmp_path) as runner:
        cell = await asyncio.create_subprocess_exec(
            *runner.command,
            "cell",
            runner.session_id,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            env=runner.env,
        )
        out, _ = await asyncio.wait_for(
            cell.communicate(
                json.dumps(
                    {"code": "import time\ntime.sleep(60)", "timeout": _CELL_SECONDS}
                ).encode()
                + b"\n"
            ),
            _CELL_SECONDS + _CELL_ANSWER_SLACK_SECONDS,
        )

    result = json.loads(out.decode().strip().splitlines()[-1])["result"]
    assert result["error"]


@pytest.mark.regression
async def test_nothing_pastes_what_another_users_session_copied(gated: _Gated) -> None:
    field = "document.querySelector('input[type=text]')"
    async with httpx.AsyncClient(
        base_url=gated.host.url, headers={BROWSER_HOST_KEY_HEADER: _KEY}, timeout=30
    ) as http:
        mine, theirs = [(await http.post("/sessions", json={})).json() for _ in range(2)]
        async with (
            websockets.connect(mine["cdp_ws"], max_size=None) as my_ws,
            websockets.connect(theirs["cdp_ws"], max_size=None) as their_ws,
            websockets.connect(theirs["live_ws"], max_size=None) as their_live,
        ):
            me = _Sandbox(http, mine["session_id"], my_ws)
            them = _Sandbox(http, theirs["session_id"], their_ws)
            for one in (me, them):
                await one.open(gated.site.url("/form"))
                await one.focus("input[type=text]")
            await me.send("Input.insertText", text="private")
            for key, code in (("a", 65), ("c", 67)):
                await me.send(
                    "Input.dispatchKeyEvent",
                    type="rawKeyDown",
                    key=key,
                    windowsVirtualKeyCode=code,
                    modifiers=2,
                )
            x, y = await them.centre("input[type=text]")
            paste: dict[str, Any] = {"key": "v", "windowsVirtualKeyCode": 86, "modifiers": 2}
            middle: dict[str, Any] = {"x": x, "y": y, "button": "middle", "clickCount": 1}

            for viewer_says in (
                {"type": "key", "event": "keyDown", **paste},
                {"type": "mouse", "event": "mousePressed", **middle},
                {"type": "mouse", "event": "mouseReleased", **middle},
                {"type": "text", "text": "mine"},
            ):
                await their_live.send(json.dumps(viewer_says))
            await them.until(f"{field}.value.includes('mine')")
            await them.send("Input.dispatchKeyEvent", type="rawKeyDown", **paste)
            await them.send("Input.dispatchKeyEvent", type="keyDown", commands=["paste"])
            for event in ("mousePressed", "mouseReleased"):
                await them.send("Input.dispatchMouseEvent", type=event, **middle)

            assert await me.read(f"{field}.value") == "private"
            assert await them.read(f"{field}.value") == "mine"
        for session in (mine, theirs):
            await http.delete(f"/sessions/{session['session_id']}")
