import asyncio
import base64
from collections.abc import Callable, Iterator
import pathlib
import tempfile
from types import SimpleNamespace
from typing import cast
import weakref

from browser_use.agent.views import ActionResult
from browser_use.browser.events import BrowserConnectedEvent
from browser_use.browser.views import BrowserStateSummary, PageInfo, TabInfo
from browser_use.dom.views import EnhancedDOMTreeNode, SerializedDOMState
from bubus import BaseEvent, EventBus
import pytest

from app.config.settings import settings
from app.constants.browser import BrowserEngine
from app.services.browser.driver import page as driver_mod
from app.services.browser.driver.cdp import PageUnresponsive
from app.services.browser.driver.chat_model import MeteredChatModel
from app.services.browser.driver.page import (
    PAGE_CONTEXT_SCRIPT,
    FieldValue,
    PageDriver,
    _page_read,
)
from app.services.browser.driver.session import GaiaBrowserSession
from app.services.browser.driver.tab import CdpTab
from app.services.browser.steps import Click, Navigate, PageContext, Press, StepKind, Type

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

SECRETS: dict[str, str | dict[str, str]] = {"https://shop.test": {"pw": "hunter2"}}
READ = "<url>\nhttps://shop.test\n</url>\n<result>\nDocument page title: Not available\n</result>"


class _Bus:
    def __init__(self) -> None:
        self.handlers: dict[type, object] = {}

    def on(self, event: type, handler: object) -> None:
        self.handlers[event] = handler


class _Send:
    """CDP's send namespace: the page's evaluate, focus emulation, page events and a capture."""

    def __init__(self, session: "_FakeSession") -> None:
        self.Runtime = self
        self.Page = self
        self.Emulation = self
        self._session = session

    async def evaluate(self, *, params: dict[str, object], session_id: str) -> dict[str, object]:
        self._session.sent.append(("evaluate", params, session_id))
        return {"result": {"type": "object", "value": self._session.value}}

    async def setFocusEmulationEnabled(
        self, *, params: dict[str, object], session_id: str
    ) -> dict[str, object]:
        return {}

    async def enable(self, *, session_id: str) -> dict[str, object]:
        return {}

    async def getLayoutMetrics(self, *, session_id: str) -> dict[str, object]:
        self._session.sent.append(("metrics", {}, session_id))
        return {"cssVisualViewport": self._session.viewport}

    async def captureScreenshot(
        self, *, params: dict[str, object], session_id: str
    ) -> dict[str, str]:
        self._session.sent.append(("capture", params, session_id))
        return {"data": base64.b64encode(b"jpeg-bytes").decode()}


class _Listen:
    """CDP's register namespace: every handler a tab registers, by method."""

    def __getattr__(self, domain: str) -> SimpleNamespace:
        return SimpleNamespace(targetCreated=_ignore, domContentEventFired=_ignore)


def _ignore(handler: object) -> None:
    del handler


class _CDP:
    def __init__(self, session: "_FakeSession") -> None:
        self.session_id = "cdp-1"
        self.target_id = "TARGET00AB12"
        self.cdp_client = SimpleNamespace(send=_Send(session), register=_Listen())


class _FakeSession:
    """Browser-Use's session as PageDriver reaches it."""

    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        self.event_bus = _Bus()
        self.started = False
        self.stopped = False
        self.agent_focus_target_id = "TARGET00AB12"
        tabs = {"TARGET00AB12": SimpleNamespace(url="https://shop.test/cart")}
        self.session_manager = SimpleNamespace(get_target=tabs.get)
        self.nodes: dict[int, EnhancedDOMTreeNode] = {}
        self.value: object = None
        self.title: str | None = "Cart"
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

    async def document_title(self) -> str | None:
        return self.title

    async def get_or_create_cdp_session(self, *, focus: bool) -> _CDP:
        self.focus.append(focus)
        return _CDP(self)


def _driver(session: _FakeSession | None = None) -> tuple[PageDriver, _FakeSession]:
    fake = session or _FakeSession()
    return PageDriver(cast(GaiaBrowserSession, fake), BrowserEngine.CHROMIUM), fake


class SlowStep(BaseEvent[None]):
    pass


class NextStep(BaseEvent[None]):
    pass


class OuterStep(BaseEvent[None]):
    pass


class InnerStep(BaseEvent[None]):
    pass


class _LiveBusSession(_FakeSession):
    """A session whose start, as Browser-Use's does, puts its own event bus to work."""

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self.bus = EventBus(name=f"Browser{len(EventBus.all_instances)}")

    async def start(self) -> None:
        self.bus.on(InnerStep, lambda event: None)
        await self.bus.dispatch(InnerStep())


class _OtherBrowserFirst(weakref.WeakSet[EventBus]):
    """bubus's registry of buses, iterated newest first: a WeakSet promises no order."""

    def __iter__(self) -> Iterator[EventBus]:
        return iter(sorted(super().__iter__(), key=lambda bus: bus.name, reverse=True))


async def test_one_browsers_handlers_never_run_beside_each_other_when_another_awaits_a_child_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A per-browser bubus lock let the awaiting browser drain the other's queue beside its running handler."""
    monkeypatch.setattr(EventBus, "all_instances", _OtherBrowserFirst())
    monkeypatch.setattr(driver_mod, "GaiaBrowserSession", _LiveBusSession)

    async def connect() -> _LiveBusSession:
        driver = await PageDriver.connect(
            cdp_url="ws://host/cdp", user_id="u1", fortress=True, engine=BrowserEngine.CHROMIUM
        )
        return cast(_LiveBusSession, driver._session)

    # Each browser connects in a tool call of its own, as the executor's are.
    first, second = [await asyncio.create_task(connect()) for _ in range(2)]
    release, queued = asyncio.Event(), asyncio.Event()
    running: list[str] = []
    beside: list[list[str]] = []

    async def slow(event: SlowStep) -> None:
        running.append("slow")
        await release.wait()
        running.remove("slow")

    async def after(event: NextStep) -> None:
        beside.append(list(running))

    async def outer(event: OuterStep) -> None:
        await queued.wait()
        await first.bus.dispatch(InnerStep())

    second.bus.on(SlowStep, slow)
    second.bus.on(NextStep, after)
    first.bus.on(OuterStep, outer)
    second.bus.dispatch(SlowStep())
    awaiting = first.bus.dispatch(OuterStep())
    await asyncio.sleep(0.05)
    finished = second.bus.dispatch(NextStep())
    queued.set()
    await asyncio.sleep(0.05)
    release.set()
    await asyncio.wait_for(asyncio.gather(awaiting, finished), timeout=5)
    for session in (first, second):
        await session.bus.stop()

    assert beside == [[]]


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
    assert session.event_bus.handlers == {BrowserConnectedEvent: driver.stalls.attach}
    await driver.stalls.attach(cast(BrowserConnectedEvent, None))
    assert len(session.registered) == 5
    assert isinstance(driver.tab, CdpTab)
    assert driver.tab._browser is session
    assert driver.tab._engine is BrowserEngine.OBSCURA
    await driver.disconnect()


class _RefusedSession(_FakeSession):
    async def start(self) -> None:
        raise RuntimeError("the host refused the attach")


async def test_a_session_that_fails_to_start_raises_its_own_error_and_leaves_no_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folders: list[str] = []
    made = tempfile.mkdtemp

    def mkdtemp(prefix: str) -> str:
        folders.append(made(prefix=prefix))
        return folders[-1]

    monkeypatch.setattr(driver_mod, "GaiaBrowserSession", _RefusedSession)
    monkeypatch.setattr("app.services.browser.driver.page.tempfile.mkdtemp", mkdtemp)

    with pytest.raises(RuntimeError, match="the host refused the attach"):
        await PageDriver.connect(
            cdp_url="ws://host/cdp/s1", user_id="u1", fortress=False, engine=BrowserEngine.CHROMIUM
        )

    [folder] = folders
    assert not pathlib.Path(folder).exists()


def test_a_driver_keeps_its_page_reads_in_an_empty_folder_of_its_own() -> None:
    driver, _ = _driver()
    assert pathlib.Path(driver._files.base_dir).name.startswith("gaia-browser-")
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


async def test_read_numbers_the_page_and_reads_its_filled_fields_through_the_tab() -> None:
    driver, session = _driver()
    session.value = [{"label": "Name", "value": "Ada"}]
    page = await driver.read()
    assert page.field_values == (FieldValue(label="Name", value="Ada"),)
    [(_, params, session_id)] = session.sent
    assert "querySelectorAll('input, select, textarea')" in str(params["expression"])
    # The one evaluate: by value, a promise awaited, on the focused tab without taking focus.
    assert (params["returnByValue"], params["awaitPromise"], session_id) == (True, True, "cdp-1")
    assert set(session.focus) == {False}
    assert page.url == "https://shop.test/cart"
    await driver.disconnect()


class _Registry:
    """Browser-Use's own act: records what it was asked to run and answers with result."""

    def __init__(self, result: ActionResult) -> None:
        self.calls: list[dict[str, object]] = []
        self.result = result

    async def act(self, **kwargs: object) -> ActionResult:
        self.calls.append(kwargs)
        return self.result


def _registry(
    monkeypatch: pytest.MonkeyPatch, driver: PageDriver, result: ActionResult | None = None
) -> _Registry:
    registry = _Registry(result or ActionResult())
    monkeypatch.setattr(driver._tools, "act", registry.act)
    return registry


async def test_a_step_runs_as_its_registry_action_with_the_drivers_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver, session = _driver()
    registry = _registry(monkeypatch, driver, ActionResult(error="boom", extracted_content="read"))
    outcome = await driver.run_step(Click(action=StepKind.CLICK, index=3), SECRETS)
    assert (outcome.error, outcome.content) == ("boom", "read")
    [call] = registry.calls
    action = call["action"]
    assert hasattr(action, "model_dump")
    assert action.model_dump(exclude_unset=True) == {"click": {"index": 3}}
    assert call["browser_session"] is session
    assert call["page_extraction_llm"] is None
    # Only input is given secret values: every other action keeps the placeholder.
    assert call["sensitive_data"] is None
    assert call["file_system"] is driver._files
    await driver.disconnect()


async def test_a_page_read_runs_extract_with_its_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    driver, _ = _driver()
    registry = _registry(monkeypatch, driver, ActionResult(extracted_content=READ))
    reader = cast(MeteredChatModel, object())
    await driver.extract("price", reader)
    [call] = registry.calls
    action = call["action"]
    assert hasattr(action, "model_dump")
    assert action.model_dump(exclude_unset=True) == {
        "extract": {"query": "price", "extract_links": False, "start_from_char": 0}
    }
    assert call["page_extraction_llm"] is reader
    await driver.disconnect()


async def test_an_input_gets_the_secret_values_on_its_site(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver, _ = _driver()
    registry = _registry(monkeypatch, driver)
    await driver.run_step(Type(action=StepKind.TYPE, index=3, text="<secret>pw</secret>"), SECRETS)
    [call] = registry.calls
    assert call["sensitive_data"] == SECRETS
    await driver.disconnect()


async def test_an_action_the_secret_guard_refuses_never_reaches_browser_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver, _ = _driver()
    registry = _registry(monkeypatch, driver)
    outcome = await driver.run_step(
        Press(action=StepKind.PRESS, keys="<secret>pw</secret>"), SECRETS
    )
    assert registry.calls == []
    assert outcome.error == "pw is typed only into its field, never as keys; nothing was typed."
    assert outcome.content is None
    await driver.disconnect()


async def test_an_extract_carries_the_pages_real_title(monkeypatch: pytest.MonkeyPatch) -> None:
    """The page's markdown has no <title>: asked for it, extract said "Not available"."""
    driver, session = _driver()
    _registry(monkeypatch, driver, ActionResult(extracted_content=READ))
    reader = cast(MeteredChatModel, object())
    titled = await driver.extract("title", reader)
    session.title = None
    untitled = await driver.extract("title", reader)
    assert titled.content == f"<page_title>\nCart\n</page_title>\n{READ}"
    assert untitled.content == READ
    await driver.disconnect()


@pytest.mark.parametrize(
    ("extracts", "result"),
    [
        (False, ActionResult(extracted_content="Clicked First result")),
        (True, ActionResult(extracted_content=READ, error="page changed")),
        (True, ActionResult(extracted_content=None)),
    ],
)
async def test_any_other_result_is_left_as_browser_use_gave_it(
    monkeypatch: pytest.MonkeyPatch, extracts: bool, result: ActionResult
) -> None:
    driver, _ = _driver()
    _registry(monkeypatch, driver, result)
    outcome = (
        await driver.extract("a", cast(MeteredChatModel, object()))
        if extracts
        else await driver.run_step(Click(action=StepKind.CLICK, index=1), None)
    )
    assert (outcome.error, outcome.content) == (result.error, result.extracted_content)
    await driver.disconnect()


async def test_url_and_focused_tab_are_the_sessions() -> None:
    driver, _ = _driver()
    assert await driver.url() == "https://shop.test/cart"
    assert driver.focused_tab() == "TARGET00AB12"
    await driver.disconnect()


async def test_page_context_is_what_the_page_says_of_itself() -> None:
    driver, session = _driver()
    session.value = {
        "title": "Apply",
        "headings": ["Apply", "Your company"],
        "site_name": "",
        "url": "https://apply.test/",
        "step": 2,
        "steps": 3,
    }
    page = await driver.page_context()
    assert page == PageContext(
        title="Apply",
        headings=("Apply", "Your company"),
        url="https://apply.test/",
        step=2,
        steps=3,
    )
    [(_, params, _)] = session.sent
    assert params["expression"] == PAGE_CONTEXT_SCRIPT
    await driver.disconnect()


async def test_a_page_that_does_not_answer_gives_an_empty_page_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver, _ = _driver()

    async def unresponsive(expression: str) -> object:
        raise PageUnresponsive(expression)

    monkeypatch.setattr(driver.tab, "evaluate", unresponsive)
    assert await driver.page_context() == PageContext()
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


async def test_a_page_whose_host_resolves_private_is_refused_before_the_browser_opens_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1: a start page resolving to a tailnet address reached the host; #2099 refused it by DNS."""
    driver, _ = _driver()
    registry = _registry(monkeypatch, driver)
    tailnet = {"docs.lab.example": ["100.126.190.120"]}
    monkeypatch.setattr("app.utils.url_safety._resolve", lambda host, port: tailnet[host])
    outcome = await driver.run_step(
        Navigate(action=StepKind.NAVIGATE, url="https://docs.lab.example/"), None
    )
    assert registry.calls == []
    assert outcome.error is not None
    assert "docs.lab.example resolves to 100.126.190.120" in outcome.error
    await driver.disconnect()


async def test_a_private_page_on_an_origin_the_hosts_may_reach_is_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver, _ = _driver()
    registry = _registry(monkeypatch, driver)
    monkeypatch.setattr("app.utils.url_safety._resolve", lambda host, port: ["127.0.0.1"])
    monkeypatch.setattr(
        settings, "BROWSER_HOST_ALLOW_PRIVATE_ORIGINS", frozenset({"https://site.test:8443"})
    )
    await driver.run_step(Navigate(action=StepKind.NAVIGATE, url="https://site.test:8443/a"), None)
    assert len(registry.calls) == 1
    await driver.disconnect()
