import base64
from collections.abc import Awaitable, Callable
import pathlib
from typing import cast

from browser_use.agent.views import ActionResult
from browser_use.browser.events import BrowserConnectedEvent, NavigationCompleteEvent
from browser_use.browser.views import BrowserStateSummary, PageInfo, TabInfo
from browser_use.dom.views import EnhancedDOMTreeNode, SerializedDOMState
import pytest

from app.constants.browser import BrowserEngine
from app.services.browser.browser_use_session import GaiaBrowserSession
from app.services.browser.jev.page import JevPage, PageAction
from app.services.browser.llm import MeteredChatModel
from app.services.browser.native import driver as driver_mod
from app.services.browser.native.driver import (
    FieldValue,
    PageDriver,
    _page_read,
)

# --- _page_read ------------------------------------------------------------------


def _state(page_info: PageInfo | None) -> BrowserStateSummary:
    return BrowserStateSummary(
        dom_state=SerializedDOMState(_root=None, selector_map={}),
        url="https://shop.test/cart",
        title="Cart",
        tabs=[TabInfo(url="https://shop.test/cart", title="Cart", target_id="TARGET00AB12")],
        page_info=page_info,
        closed_popup_messages=["Leave site?"],
    )


def _info(viewport_height: int) -> PageInfo:
    return PageInfo(
        viewport_width=1000,
        viewport_height=viewport_height,
        page_width=1000,
        page_height=4000,
        scroll_x=0,
        scroll_y=500,
        pixels_above=500,
        pixels_below=2000,
        pixels_left=0,
        pixels_right=0,
    )


def test_a_read_carries_the_page_its_tabs_by_short_id_and_its_dialogs() -> None:
    values = [FieldValue(label="Name", value="Ada")]
    page = _page_read(_state(_info(1000)), values)
    assert page.url == "https://shop.test/cart"
    assert page.title == "Cart"
    assert [(t.tab_id, t.url, t.title) for t in page.tabs] == [
        ("AB12", "https://shop.test/cart", "Cart")
    ]
    assert (page.screens_above, page.screens_below) == (0.5, 2.0)
    assert page.elements == SerializedDOMState(_root=None, selector_map={}).llm_representation()
    assert page.dialogs == ("Leave site?",)
    assert page.field_values == tuple(values)


def test_a_one_pixel_viewport_still_measures_scroll() -> None:
    page = _page_read(_state(_info(1)), [])
    assert (page.screens_above, page.screens_below) == (500.0, 2000.0)


@pytest.mark.parametrize("info", [None, _info(0), _info(-1)])
def test_a_page_with_no_viewport_height_says_no_scroll(info: PageInfo | None) -> None:
    page = _page_read(_state(info), [])
    assert (page.screens_above, page.screens_below) == (None, None)


# --- PageDriver over a fake Browser-Use session ----------------------------------


class _Bus:
    def __init__(self) -> None:
        self.handlers: dict[type, object] = {}

    def on(self, event: type, handler: object) -> None:
        self.handlers[event] = handler


class _Send:
    """CDP's send namespace: Runtime.evaluate, Page.getLayoutMetrics and Page.captureScreenshot."""

    def __init__(self, session: "_FakeSession") -> None:
        self.Runtime = self
        self.Page = self
        self._session = session

    async def evaluate(self, *, params: dict[str, object], session_id: str) -> dict[str, object]:
        self._session.sent.append(("evaluate", params, session_id))
        return {"result": {"value": self._session.value}}

    async def getLayoutMetrics(self, *, session_id: str) -> dict[str, object]:
        self._session.sent.append(("metrics", {}, session_id))
        return {"cssVisualViewport": self._session.viewport}

    async def captureScreenshot(
        self, *, params: dict[str, object], session_id: str
    ) -> dict[str, str]:
        self._session.sent.append(("capture", params, session_id))
        return {"data": base64.b64encode(b"jpeg-bytes").decode()}


class _CDP:
    def __init__(self, session: "_FakeSession") -> None:
        self.session_id = "cdp-1"
        self.cdp_client = type("Client", (), {"send": _Send(session)})()


class _FakeSession:
    """Browser-Use's session as PageDriver reaches it."""

    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        self.event_bus = _Bus()
        self.started = False
        self.stopped = False
        self.agent_focus_target_id = "TARGET00AB12"
        self.nodes: dict[int, EnhancedDOMTreeNode] = {}
        self.value: object = None
        self.viewport: dict[str, float] = {}
        self.sent: list[tuple[str, dict[str, object], str]] = []
        self.focus: list[bool] = []
        self.registered: list[str] = []
        self.cdp_client = type("Client", (), {"register": type("Register", (), {"Page": self})()})()

    def __getattr__(self, name: str) -> Callable[[object], None]:
        if not name.startswith("frame") and not name.startswith("load"):
            raise AttributeError(name)
        return lambda handler: self.registered.append(name)

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True

    async def get_browser_state_summary(self, *, include_screenshot: bool) -> BrowserStateSummary:
        assert include_screenshot is False
        return _state(_info(1000))

    async def get_element_by_index(self, index: int) -> EnhancedDOMTreeNode | None:
        return self.nodes.get(index)

    async def get_current_page_url(self) -> str:
        return "https://shop.test/cart"

    async def document_title(self) -> str:
        return "Cart"

    async def get_or_create_cdp_session(self, *, focus: bool) -> _CDP:
        self.focus.append(focus)
        return _CDP(self)


def _driver(session: _FakeSession | None = None) -> tuple[PageDriver, _FakeSession]:
    fake = session or _FakeSession()
    return PageDriver(cast(GaiaBrowserSession, fake), BrowserEngine.CHROMIUM), fake


async def test_connect_starts_a_session_on_the_context_with_its_load_watch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(driver_mod, "GaiaBrowserSession", _FakeSession)
    driver = await PageDriver.connect(
        cdp_url="ws://host/cdp/s1", user_id="u1", fortress=True, engine=BrowserEngine.OBSCURA
    )
    session = cast(_FakeSession, driver._session)
    assert session.kwargs == {"cdp_url": "ws://host/cdp/s1", "user_id": "u1", "fortress": True}
    assert session.started
    assert session.event_bus.handlers == {
        BrowserConnectedEvent: driver.stalls.attach,
        NavigationCompleteEvent: driver.stalls.on_navigation_complete,
    }
    await driver.stalls.attach(cast(BrowserConnectedEvent, None))
    assert len(session.registered) == 5
    assert driver.jev_page(_let_through)._engine is BrowserEngine.OBSCURA
    await driver.disconnect()


async def _let_through(action: PageAction) -> None:
    del action


def test_a_driver_keeps_its_page_reads_in_an_empty_folder_of_its_own() -> None:
    driver, _ = _driver()
    assert pathlib.Path(driver._files.base_dir).name.startswith("gaia-native-browser-")
    assert driver._files.files == {}


async def test_disconnect_stops_the_session_its_load_watch_and_removes_its_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver, session = _driver()
    closed: list[bool] = []
    monkeypatch.setattr(driver.stalls, "close", lambda: closed.append(True))
    files = driver._files.base_dir
    assert pathlib.Path(files).is_dir()
    await driver.disconnect()
    assert session.stopped
    assert closed == [True]
    assert not pathlib.Path(files).exists()


async def test_read_numbers_the_page_and_reads_its_filled_fields() -> None:
    driver, session = _driver()
    session.value = [{"label": "Name", "value": "Ada"}]
    page = await driver.read()
    assert page.field_values == (FieldValue(label="Name", value="Ada"),)
    [(_, params, _)] = session.sent
    assert "querySelectorAll('input, select, textarea')" in str(params["expression"])
    assert page.url == "https://shop.test/cart"
    await driver.disconnect()


async def test_act_runs_the_named_registry_action_with_the_drivers_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver, session = _driver()
    calls: list[dict[str, object]] = []

    async def act(**kwargs: object) -> ActionResult:
        calls.append(kwargs)
        return ActionResult(error="boom", extracted_content="read")

    monkeypatch.setattr(driver._tools, "act", act)
    reader = cast(MeteredChatModel, object())
    outcome = await driver.act("click", {"index": 3}, {"x": "y"}, reader=reader)
    assert (outcome.error, outcome.content) == ("boom", "read")
    [call] = calls
    action = call["action"]
    assert hasattr(action, "model_dump")
    assert action.model_dump(exclude_unset=True) == {"click": {"index": 3}}
    assert call["browser_session"] is session
    assert call["page_extraction_llm"] is reader
    assert call["sensitive_data"] == {"x": "y"}
    assert call["file_system"] is driver._files
    await driver.disconnect()


def test_the_drivers_actions_have_no_done_action() -> None:
    driver, _ = _driver()
    assert "done" not in driver._tools.registry.registry.actions


async def test_url_focused_tab_and_title_are_the_sessions() -> None:
    driver, _ = _driver()
    assert await driver.url() == "https://shop.test/cart"
    assert driver.focused_tab() == "TARGET00AB12"
    assert await driver.title() == "Cart"
    await driver.disconnect()


async def test_evaluate_returns_the_expressions_value_by_value() -> None:
    driver, session = _driver()
    session.value = 42
    assert await driver.evaluate("1 + 41") == 42
    assert session.sent == [("evaluate", {"expression": "1 + 41", "returnByValue": True}, "cdp-1")]
    assert session.focus == [False]
    await driver.disconnect()


@pytest.mark.parametrize(("width", "scale"), [(2048, 0.5), (0, 1024.0)])
async def test_photograph_captures_the_viewport_scaled_to_the_shot_width(
    width: int, scale: float
) -> None:
    driver, session = _driver()
    session.viewport = {"pageX": 10, "pageY": 20, "clientWidth": width, "clientHeight": 800}
    assert await driver.photograph() == b"jpeg-bytes"
    capture = session.sent[-1]
    assert capture == (
        "capture",
        {
            "format": "jpeg",
            "quality": 60,
            "clip": {"x": 10, "y": 20, "width": width, "height": 800, "scale": scale},
        },
        "cdp-1",
    )
    assert session.sent[0] == ("metrics", {}, "cdp-1")
    assert session.focus == [False]
    await driver.disconnect()


async def test_jev_page_drives_this_session_with_the_given_withhold() -> None:
    driver, session = _driver()

    async def withhold(action: PageAction) -> None:
        del action

    check: Callable[[PageAction], Awaitable[None]] = withhold
    page = driver.jev_page(check)
    assert isinstance(page, JevPage)
    assert page._browser is session
    assert page._engine is BrowserEngine.CHROMIUM
    assert page._withhold is check
    await driver.disconnect()
