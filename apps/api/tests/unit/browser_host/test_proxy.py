"""Regression: the CDP proxy did not allowlist navigation schemes.

Before the fix, Page.navigate/Target.createTarget requests reached
Chromium unfiltered. The agent renders attacker-influenced pages, so a
prompt-injected link could steer the browser at file:///etc/passwd or
chrome://settings — Network.setBlockedURLs only filters subresources,
never a top-level navigation, so this has to be enforced in the proxy itself.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import copy
import json
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock

from fastapi import WebSocketDisconnect
from pydantic import JsonValue
import pytest
from starlette.websockets import WebSocketState

from app.browser_host import context_filter, proxy
from app.browser_host.cdp_mux import CdpCommandError
from app.browser_host.cdp_policy import DOWNLOAD_BEGINS, DOWNLOAD_PROGRESS
from app.browser_host.context_filter import (
    _navigation_url,
    _refused_navigation_url,
    filter_downstream,
    refusal_reason,
    refused_private_target,
    rewrite_upstream,
    without_secrets,
)
from app.browser_host.downloads import SessionDownloads
from app.browser_host.gate_records import SecretDocument
from app.browser_host.host import AgentPointer
from app.browser_host.page_inspector import URL_SCRIPT
from app.browser_host.proxy import run_cdp_proxy
from app.browser_host.proxy_gate import refusal_reply
from app.browser_host.sandbox_wire import (
    ATTACH_FILE_METHOD,
    BATCH_METHOD,
    DOWNLOAD_PART_METHOD,
    DOWNLOADS_METHOD,
    FILE_PART_METHOD,
    REFUSAL_KEY,
    RefusalKind,
)
from app.config.browser_host_settings import browser_host_settings
from app.constants.browser import SECRET_MASK, SECRET_PAGE_READ
from app.constants.log_tags import LogTag
from tests.helpers import captured_wide_event, present
from tests.unit.browser_host.conftest import FakeMux, make_session


@pytest.mark.unit
@pytest.mark.parametrize(
    ("method", "url", "expected_refusal"),
    [
        ("Page.navigate", "file:///etc/passwd", "file:///etc/passwd"),
        ("Target.createTarget", "chrome://settings", "chrome://settings"),
        ("Page.navigate", "https://example.com", None),
        ("Target.createTarget", "http://example.com", None),
        ("Page.navigate", "about:blank", None),
        ("Page.navigate", None, None),
        ("Page.enable", "file:///etc/passwd", None),
        ("Page.navigate", "example.com/login", "example.com/login"),
        ("Page.navigate", "/relative/path", "/relative/path"),
    ],
    ids=[
        "file-scheme-refused",
        "chrome-scheme-refused",
        "https-allowed",
        "http-allowed",
        "about-blank-allowed",
        "navigate-with-no-url-allowed",
        "non-navigation-method-never-refused",
        "scheme-less-refused",
        "relative-refused",
    ],
)
def test_refused_navigation_url(method: str, url: str | None, expected_refusal: str | None) -> None:
    params: dict[str, Any] = {} if url is None else {"url": url}
    message = {"id": 1, "method": method, "params": params}

    assert _refused_navigation_url(message) == expected_refusal


@pytest.mark.unit
@pytest.mark.parametrize(
    "method",
    ["Browser.setDownloadBehavior", "Page.setDownloadBehavior"],
)
def test_setdownloadbehavior_is_refused(method: str) -> None:
    """A client cannot move where the session downloads, even though DownloadsWatchdog sends its own folder on every run."""
    message = {
        "id": 7,
        "method": method,
        "params": {"behavior": "allow", "downloadPath": "/tmp/browser-use-downloads"},
    }

    reason = refusal_reason(message)

    assert reason is not None
    assert "the host decides" in reason


@pytest.mark.unit
def test_ordinary_command_is_forwarded() -> None:
    """The refusal check must not block anything browser-use legitimately sends."""
    assert refusal_reason({"id": 8, "method": "Page.enable", "params": {}}) is None
    assert (
        refusal_reason(
            {"id": 9, "method": "Page.navigate", "params": {"url": "https://example.com"}}
        )
        is None
    )


def test_context_lifecycle_is_refused() -> None:
    """A session must not mint or dispose contexts itself — the host owns the context lifecycle so untracked contexts can't escape capacity/reaper math."""
    for method in ("Target.createBrowserContext", "Target.disposeBrowserContext"):
        msg: dict[str, Any] = {"id": 1, "method": method, "params": {}}
        reason = refusal_reason(msg)
        assert reason is not None
        assert "context lifecycle" in reason


@pytest.mark.parametrize(
    "method",
    ["Target.getBrowserContexts", "Browser.close", "Browser.crash", "Browser.crashGpuProcess"],
)
def test_a_browser_wide_command_is_refused(method: str) -> None:
    """Listing contexts leaks every tenant's ids; closing or crashing ends every tenant's browser."""
    assert refusal_reason({"id": 1, "method": method}) == (
        f"{method} refused: it reaches past this session's browser context"
    )


@pytest.mark.parametrize(
    "method",
    [
        "Storage.getCookies",
        "Network.getCookies",
        "Browser.setPermission",
        "Browser.getWindowForTarget",
        "Page.addScriptToEvaluateOnNewDocument",
        "Fetch.enable",
    ],
)
def test_a_command_off_the_allowlist_is_refused(method: str) -> None:
    """Cookie jars, permissions and page-wide hooks are not the sandbox's to touch, in any context."""
    assert refusal_reason({"id": 1, "method": method}) == (
        f"{method} refused: not available to the sandbox"
    )


def test_a_new_page_opens_in_this_context_whatever_it_names() -> None:
    """Without a context it opens in the browser's default one, whose jar every tenant shares."""
    named = {"id": 1, "method": "Target.createTarget", "params": {"browserContextId": _FOREIGN}}
    bare = {"id": 2, "method": "Target.createTarget"}

    assert rewrite_upstream(named, _OWN, set())["params"]["browserContextId"] == _OWN
    assert rewrite_upstream(bare, _OWN, set())["params"] == {"browserContextId": _OWN}


# ---------------------------------------------------------------------------
# _refused_private_target — the SSRF guard on explicit navigations
# ---------------------------------------------------------------------------


async def test_a_target_resolving_to_a_private_address_is_refused(monkeypatch) -> None:
    guard = AsyncMock(
        side_effect=ValueError("refusing to connect to non-public address 169.254.169.254")
    )
    monkeypatch.setattr(context_filter, "assert_public_http_url", guard)

    reason = await refused_private_target(
        {"id": 3, "method": "Page.navigate", "params": {"url": "http://metadata.internal/latest"}}
    )

    assert reason == (
        "navigation to http://metadata.internal/latest refused: "
        "refusing to connect to non-public address 169.254.169.254"
    )
    guard.assert_awaited_once_with("http://metadata.internal/latest")


async def test_a_public_target_is_forwarded(monkeypatch) -> None:
    guard = AsyncMock()
    monkeypatch.setattr(context_filter, "assert_public_http_url", guard)

    assert (
        await refused_private_target(
            {"id": 3, "method": "Target.createTarget", "params": {"url": "https://example.com"}}
        )
        is None
    )
    guard.assert_awaited_once_with("https://example.com")


async def test_only_an_allowed_private_origin_skips_the_resolver(monkeypatch) -> None:
    """The test stack's fixture site is reachable on its exact origin; its host on another port is not."""
    guard = AsyncMock(side_effect=ValueError("refusing to connect to non-public address 127.0.0.1"))
    monkeypatch.setattr(context_filter, "assert_public_http_url", guard)
    monkeypatch.setattr(
        browser_host_settings,
        "BROWSER_HOST_ALLOW_PRIVATE_ORIGINS",
        frozenset({"http://localhost:8123"}),
    )

    allowed = await refused_private_target(
        {"id": 1, "method": "Page.navigate", "params": {"url": "HTTP://LocalHost:8123/form?x=1"}}
    )
    other_port = await refused_private_target(
        {"id": 2, "method": "Page.navigate", "params": {"url": "http://localhost:8124/form"}}
    )

    assert allowed is None
    assert other_port == (
        "navigation to http://localhost:8124/form refused: "
        "refusing to connect to non-public address 127.0.0.1"
    )
    guard.assert_awaited_once_with("http://localhost:8124/form")


async def test_non_navigations_and_the_blank_page_skip_the_resolver(monkeypatch) -> None:
    guard = AsyncMock()
    monkeypatch.setattr(context_filter, "assert_public_http_url", guard)

    for message in (
        {"id": 1, "method": "Page.enable", "params": {}},
        {"id": 4, "method": "Page.navigate", "params": {"url": "about:blank"}},
    ):
        assert await refused_private_target(message) is None
    guard.assert_not_awaited()


def test_navigation_url_is_the_target_or_none_for_blank_missing_or_non_string() -> None:
    assert _navigation_url({"method": "Page.navigate", "params": {"url": "https://a.test"}}) == (
        "https://a.test"
    )
    assert _navigation_url({"method": "Page.navigate", "params": {"url": ""}}) is None
    assert _navigation_url({"method": "Page.navigate", "params": {"url": "about:blank"}}) is None
    assert _navigation_url({"method": "Page.navigate", "params": {"url": 123}}) is None
    assert _navigation_url({"method": "Page.navigate", "params": {}}) is None
    assert _navigation_url({"method": "Page.enable", "params": {"url": "https://a.test"}}) is None


def test_refusal_reason_names_the_foreign_scheme_navigation_it_refuses() -> None:
    assert (
        refusal_reason(
            {"id": 1, "method": "Page.navigate", "params": {"url": "file:///etc/passwd"}}
        )
        == "navigation to file:///etc/passwd refused: only http and https URLs are allowed"
    )


# Context isolation: one engine carries every user's context, and a session's
# client must only ever see and create targets inside its own.

_OWN = "ctx-own"
_FOREIGN = "ctx-foreign"


def _target(context_id: str | None, target_id: str) -> dict[str, Any]:
    info: dict[str, Any] = {"targetId": target_id, "type": "page"}
    if context_id is not None:
        info["browserContextId"] = context_id
    return info


def test_a_gettargets_reply_lists_only_this_sessions_targets() -> None:
    asked: set[int] = set()
    rewrite_upstream({"id": 5, "method": "Target.getTargets"}, _OWN, asked)

    reply = filter_downstream(
        {
            "id": 5,
            "result": {
                "targetInfos": [
                    _target(_OWN, "mine"),
                    _target(_FOREIGN, "theirs"),
                    _target(None, "x"),
                ]
            },
        },
        _OWN,
        asked,
    )

    assert reply == {"id": 5, "result": {"targetInfos": [_target(_OWN, "mine")]}}
    # Answered once: the id is free for the client's next, unrelated command.
    assert asked == set()


def test_a_reply_to_a_command_that_was_not_gettargets_is_passed_untouched() -> None:
    asked: set[int] = set()
    rewrite_upstream({"id": 5, "method": "Target.getTargets"}, _OWN, asked)
    other = {"id": 6, "result": {"targetInfos": [_target(_FOREIGN, "theirs")]}}

    assert filter_downstream(copy.deepcopy(other), _OWN, asked) == other
    assert asked == {5}


def test_a_gettargets_id_that_is_not_an_int_is_never_tracked() -> None:
    asked: set[int] = set()

    rewrite_upstream({"id": "5", "method": "Target.getTargets"}, _OWN, asked)

    assert asked == set()


@pytest.mark.parametrize(
    "result",
    [None, "not-a-dict", {}, {"targetInfos": "not-a-list"}],
    ids=["no-result", "non-dict-result", "no-target-infos", "non-list-target-infos"],
)
def test_a_malformed_gettargets_reply_is_passed_on_rather_than_crashing(result: Any) -> None:
    asked = {5}
    reply: dict[str, Any] = {"id": 5, "error": {"code": -1}}
    if result is not None:
        reply["result"] = result
    expected = json.loads(json.dumps(reply))

    assert filter_downstream(reply, _OWN, asked) == expected
    assert asked == set()


@pytest.mark.parametrize(
    "method", ["Target.attachedToTarget", "Target.targetCreated", "Target.targetInfoChanged"]
)
def test_a_target_event_from_another_context_is_dropped(method: str) -> None:
    event = {"method": method, "params": {"targetInfo": _target(_FOREIGN, "theirs")}}

    assert filter_downstream(event, _OWN, set()) is None


@pytest.mark.parametrize(
    "method", ["Target.attachedToTarget", "Target.targetCreated", "Target.targetInfoChanged"]
)
def test_a_target_event_from_this_context_is_delivered(method: str) -> None:
    event = {"method": method, "params": {"targetInfo": _target(_OWN, "mine")}}

    assert filter_downstream(event, _OWN, set()) == event


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"targetInfo": "not-a-dict"},
        {"targetInfo": _target(None, "browser-wide")},
        {"targetInfo": {"targetId": "t", "browserContextId": 7}},
    ],
    ids=["no-target-info", "non-dict-target-info", "no-context", "non-string-context"],
)
def test_a_target_event_naming_no_context_is_delivered(params: dict[str, Any]) -> None:
    event = {"method": "Target.targetCreated", "params": params}

    assert filter_downstream(event, _OWN, set()) == event


def test_a_target_event_without_params_is_delivered() -> None:
    event = {"method": "Target.targetInfoChanged"}

    assert filter_downstream(dict(event), _OWN, set()) == event


def test_a_non_target_event_naming_another_context_is_delivered() -> None:
    """Only the target lifecycle events are context-scoped; everything else is session-routed already."""
    event = {"method": "Page.frameNavigated", "params": {"targetInfo": _target(_FOREIGN, "t")}}

    assert filter_downstream(event, _OWN, set()) == event


def test_createtarget_is_pinned_to_this_context_even_when_the_client_names_another() -> None:
    message = {
        "id": 1,
        "method": "Target.createTarget",
        "params": {"url": "https://a.test", "browserContextId": _FOREIGN},
    }

    rewritten = rewrite_upstream(message, _OWN, set())

    assert rewritten["params"] == {"url": "https://a.test", "browserContextId": _OWN}


def test_createtarget_without_params_is_still_pinned_to_this_context() -> None:
    rewritten = rewrite_upstream({"id": 1, "method": "Target.createTarget"}, _OWN, set())

    assert rewritten["params"] == {"browserContextId": _OWN}


def test_other_commands_are_forwarded_unchanged() -> None:
    message = {"id": 1, "method": "Page.navigate", "params": {"url": "https://a.test"}}

    assert rewrite_upstream(copy.deepcopy(message), _OWN, set()) == message


def test_a_refusal_is_a_cdp_error_reply_to_the_callers_id() -> None:
    assert refusal_reply(9, "no") == {
        "id": 9,
        "error": {"code": -32000, "message": "no"},
    }


# ---------------------------------------------------------------------------
# run_cdp_proxy end to end, over a fake engine mux and a fake client socket
# ---------------------------------------------------------------------------


class _FakeClient:
    """The browser-use side: frames the test feeds in, frames the proxy sends back."""

    def __init__(self) -> None:
        self._inbound: asyncio.Queue[str | None] = asyncio.Queue()
        self.received: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.client_state = WebSocketState.CONNECTED
        self.application_state = WebSocketState.CONNECTED
        # Starlette's way of reporting a read after the socket closed, instead of a disconnect.
        self.closed_under_read = False

    def send(self, frame: dict[str, Any]) -> None:
        self._inbound.put_nowait(json.dumps(frame))

    def hang_up(self) -> None:
        self._inbound.put_nowait(None)

    async def receive_text(self) -> str:
        raw = await self._inbound.get()
        if raw is None:
            if self.closed_under_read:
                self.client_state = WebSocketState.DISCONNECTED
                raise RuntimeError('WebSocket is not connected. Need to call "accept" first.')
            raise WebSocketDisconnect
        return raw

    async def send_text(self, raw: str) -> None:
        self.received.put_nowait(json.loads(raw))

    async def next_frame(self) -> dict[str, Any]:
        return await asyncio.wait_for(self.received.get(), timeout=1.0)


class _FakeHost:
    """Records the navigation, page and focus bookkeeping the proxy reports."""

    def __init__(self) -> None:
        self.navigations_started: list[str] = []
        self.navigations_finished: list[str] = []
        self.pages_created: list[str] = []
        self.focus: list[tuple[str, str]] = []

    def note_focus(self, session_id: str, target_id: str) -> None:
        self.focus.append((session_id, target_id))

    def note_navigation_started(self, session_id: str) -> None:
        self.navigations_started.append(session_id)

    def note_navigation_finished(self, session_id: str) -> None:
        self.navigations_finished.append(session_id)

    def note_page_created(self, session_id: str) -> None:
        self.pages_created.append(session_id)


@pytest.fixture
def public_targets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every navigation target resolves public; the SSRF guard has its own tests above."""
    monkeypatch.setattr(context_filter, "assert_public_http_url", AsyncMock())


class _Proxy:
    def __init__(self) -> None:
        self.host = _FakeHost()
        self.mux = FakeMux()
        self.client = _FakeClient()
        self.session = make_session(session_id="s1", context_id=_OWN, mux=self.mux)
        self.task: asyncio.Task[None] | None = None
        self.event: dict[str, Any] = {}

    def start(self) -> None:
        self.task = asyncio.ensure_future(
            run_cdp_proxy(cast(Any, self.host), cast(Any, self.session), cast(Any, self.client))
        )

    async def stop(self) -> None:
        self.client.hang_up()
        assert self.task is not None
        await asyncio.wait_for(self.task, timeout=1.0)


@pytest.fixture
async def running(public_targets: None) -> AsyncIterator[_Proxy]:
    """Start a proxy inside a wide-event boundary, so what it logs is observable on bridge.event."""
    bridge = _Proxy()
    loop = asyncio.get_running_loop()
    escaped: list[dict[str, Any]] = []
    loop.set_exception_handler(lambda _loop, context: escaped.append(context))
    try:
        async with captured_wide_event() as event:
            bridge.event = event
            bridge.start()
            yield bridge
            if bridge.task is not None and not bridge.task.done():
                await bridge.stop()
            await asyncio.sleep(0)
    finally:
        loop.set_exception_handler(None)
    assert escaped == [], "an error escaped the proxy's tasks into the event loop"


async def test_a_client_command_reaches_the_engine_pinned_and_the_reply_comes_back(
    running: _Proxy,
) -> None:
    running.client.send({"id": 1, "method": "Target.getTargets"})
    assert await running.mux.next_forwarded() == {"id": 1, "method": "Target.getTargets"}

    running.mux.reply(
        {"id": 1, "result": {"targetInfos": [_target(_OWN, "mine"), _target(_FOREIGN, "theirs")]}}
    )

    assert await running.client.next_frame() == {
        "id": 1,
        "result": {"targetInfos": [_target(_OWN, "mine")]},
    }


async def test_a_reply_carrying_a_secret_gaia_typed_reaches_the_sandbox_masked(
    running: _Proxy,
) -> None:
    running.session.typed_secrets.add("hunter2-long")
    running.client.send({"id": 1, "method": "Target.getTargets"})
    await running.mux.next_forwarded()

    running.mux.reply({"id": 1, "result": {"targetInfos": [_target(_OWN, "hunter2-long")]}})

    assert await running.client.next_frame() == {
        "id": 1,
        "result": {"targetInfos": [_target(_OWN, SECRET_MASK)]},
    }


async def test_a_tab_the_agent_brings_forward_becomes_the_sessions_focus(running: _Proxy) -> None:
    running.client.send({"id": 7, "method": "Target.activateTarget", "params": {"targetId": "t2"}})
    running.client.send({"id": 8, "method": "Target.activateTarget", "params": {}})

    await running.mux.next_forwarded()
    await running.mux.next_forwarded()

    assert running.host.focus == [("s1", "t2")]


async def test_a_client_too_slow_for_the_engine_is_cut_off_rather_than_fed_partial_state(
    running: _Proxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    stuck = asyncio.Event()

    async def _never_delivers(_raw: str) -> None:
        await stuck.wait()

    monkeypatch.setattr(running.client, "send_text", _never_delivers)
    for index in range(proxy._DOWNSTREAM_BACKLOG_LIMIT + 2):
        running.mux.emit({"method": "Page.lifecycleEvent", "params": {"n": index}})

    assert running.task is not None
    with pytest.raises(proxy._ClientTooSlow, match="client fell 10000 frames behind the engine"):
        await asyncio.wait_for(running.task, timeout=1.0)
    assert running.mux.sinks == []


async def test_a_createtarget_opens_a_page_in_this_context_and_is_noted(running: _Proxy) -> None:
    running.client.send(
        {
            "id": 2,
            "method": "Target.createTarget",
            "params": {"url": "https://a.test", "browserContextId": _FOREIGN},
        }
    )

    forwarded = await running.mux.next_forwarded()

    assert forwarded["params"]["browserContextId"] == _OWN
    assert running.host.pages_created == ["s1"]
    assert running.host.navigations_started == []


async def test_a_navigation_is_timed_from_the_command_to_the_load_event(running: _Proxy) -> None:
    running.client.send({"id": 3, "method": "Page.navigate", "params": {"url": "https://a.test"}})
    await running.mux.next_forwarded()
    assert running.host.navigations_started == ["s1"]
    assert running.host.navigations_finished == []

    running.mux.emit({"method": "Page.loadEventFired", "params": {"timestamp": 1.0}})

    assert await running.client.next_frame() == {
        "method": "Page.loadEventFired",
        "params": {"timestamp": 1.0},
    }
    assert running.host.navigations_finished == ["s1"]
    assert running.host.pages_created == []


async def test_an_engine_event_from_another_context_never_reaches_the_client(
    running: _Proxy,
) -> None:
    running.mux.emit(
        {"method": "Target.targetCreated", "params": {"targetInfo": _target(_FOREIGN, "x")}}
    )
    running.mux.emit(
        {"method": "Target.targetCreated", "params": {"targetInfo": _target(_OWN, "y")}}
    )

    assert await running.client.next_frame() == {
        "method": "Target.targetCreated",
        "params": {"targetInfo": _target(_OWN, "y")},
    }
    assert running.client.received.empty()
    assert running.host.navigations_finished == []


@pytest.mark.parametrize(("sent_id", "reply_id"), [(4, 4), ("4", None), (None, None)])
async def test_a_refused_command_is_answered_and_never_reaches_the_engine(
    running: _Proxy, sent_id: Any, reply_id: int | None
) -> None:
    refused: dict[str, Any] = {"method": "Page.navigate", "params": {"url": "file:///etc/passwd"}}
    if sent_id is not None:
        refused["id"] = sent_id

    running.client.send(refused)
    reply = await running.client.next_frame()
    running.client.send({"id": 5, "method": "Page.enable"})
    # The next command is the first thing the engine sees: the refused one never went.
    assert await running.mux.next_forwarded() == {"id": 5, "method": "Page.enable"}

    reason = "navigation to file:///etc/passwd refused: only http and https URLs are allowed"
    assert reply == {"id": reply_id, "error": {"code": -32000, "message": reason}}
    assert running.host.navigations_started == []
    assert running.event["warnings"] == [
        {
            "msg": f"{LogTag.BROWSER} browser cdp command refused",
            "error_type": "RefusedCdpCommand",
            "browser": {"session_id": "s1", "method": "Page.navigate", "reason": reason},
        }
    ]


async def test_a_command_off_the_allowlist_never_reaches_the_engine(running: _Proxy) -> None:
    running.client.send({"id": 9, "method": "Storage.getCookies", "params": {}})

    reply = await running.client.next_frame()
    running.client.send({"id": 10, "method": "Page.enable", "params": {}})

    assert reply["id"] == 9
    assert reply["error"]["message"] == "Storage.getCookies refused: not available to the sandbox"
    assert (await running.mux.next_forwarded())["id"] == 10


async def test_a_navigation_to_a_private_address_is_refused(
    running: _Proxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        context_filter,
        "assert_public_http_url",
        AsyncMock(side_effect=ValueError("private address")),
    )

    running.client.send({"id": 6, "method": "Page.navigate", "params": {"url": "http://10.0.0.1/"}})

    assert await running.client.next_frame() == {
        "id": 6,
        "error": {
            "code": -32000,
            "message": "navigation to http://10.0.0.1/ refused: private address",
        },
    }
    assert running.mux.forwarded == []


@pytest.mark.parametrize("closed_under_read", [False, True])
async def test_the_client_hanging_up_ends_the_proxy_and_releases_the_engine_stream(
    running: _Proxy, closed_under_read: bool
) -> None:
    running.client.closed_under_read = closed_under_read
    assert len(running.mux.sinks) == 1

    await running.stop()

    # Unsubscribed: the shared engine connection outlives this client and must
    # not keep feeding a queue nobody drains.
    assert running.mux.sinks == []
    assert running.event["browser"] == {"session_id": "s1", "operation": "cdp_proxy_closed"}


async def test_the_engine_closing_ends_the_proxy(running: _Proxy) -> None:
    await running.mux.close()

    assert running.task is not None
    await asyncio.wait_for(running.task, timeout=1.0)
    assert running.mux.sinks == []


def test_a_secret_gaia_typed_is_masked_in_every_string_a_frame_carries() -> None:
    """A page script read a typed password's value back; the sandbox must never see it."""
    frame: JsonValue = {
        "id": 7,
        "result": {"result": {"type": "string", "value": "hunter2-long"}},
        "params": {"args": [{"value": "user hunter2-long!"}, 42]},
    }

    masked = without_secrets(frame, {"hunter2-long"})

    assert masked == {
        "id": 7,
        "result": {"result": {"type": "string", "value": SECRET_MASK}},
        "params": {"args": [{"value": f"user {SECRET_MASK}!"}, 42]},
    }
    assert "hunter2-long" not in json.dumps(masked)


_SIDE_EFFECT = {
    "result": {"result": {"description": "EvalError: Possible side-effect in debug-evaluate"}}
}
_WRITE = {
    "id": 41,
    "method": "Runtime.evaluate",
    "sessionId": "page-1",
    "params": {"expression": "document.title = 'x'"},
}


async def test_a_reload_is_a_fresh_load_of_the_pages_address_never_a_form_re_post(
    running: _Proxy,
) -> None:
    running.mux.evaluations[URL_SCRIPT] = {"result": {"value": "https://shop.test/thanks"}}
    running.client.send({"id": 7, "method": "Page.reload", "sessionId": "page-1", "params": {}})

    reply = await running.client.next_frame()

    assert reply["id"] == 7
    (sent,) = running.mux.exchanged
    assert (sent["method"], sent["sessionId"], sent["params"]) == (
        "Page.navigate",
        "page-1",
        {"url": "https://shop.test/thanks"},
    )


async def test_a_reload_of_a_page_whose_address_cannot_be_read_is_refused_never_sent(
    running: _Proxy,
) -> None:
    running.mux.send_error = CdpCommandError({"message": "gone"})
    running.client.send({"id": 7, "method": "Page.reload", "sessionId": "page-1", "params": {}})

    reply = await running.client.next_frame()

    assert reply["id"] == 7
    refusal = running.session.gate.refusals[
        json.loads(reply["error"]["data"])[REFUSAL_KEY]["refusal_id"]
    ]
    assert refusal.kind is RefusalKind.FORBIDDEN
    assert reply["error"]["message"] == f"{refusal.summary}: forbidden"
    assert running.event["warnings"][0]["browser"]["reason"] == refusal.summary
    assert running.mux.exchanged == []


async def test_page_javascript_runs_side_effect_free_and_its_reply_comes_back_on_the_clients_id(
    running: _Proxy,
) -> None:
    running.client.send(_WRITE)

    reply = await running.client.next_frame()

    assert reply == {"id": 41, "result": {"result": {"value": 1}}}
    (sent,) = running.mux.exchanged
    assert sent["params"] == {"expression": "document.title = 'x'", "throwOnSideEffect": True}


async def test_page_javascript_with_a_side_effect_is_held_in_the_sessions_record(
    running: _Proxy,
) -> None:
    running.mux.exchange_reply = _SIDE_EFFECT
    running.mux.evaluations[URL_SCRIPT] = {"result": {"value": "https://shop.test/"}}
    running.client.send(_WRITE)

    reply = await running.client.next_frame()

    assert reply["id"] == 41
    held = json.loads(reply["error"]["data"])
    refusal = running.session.gate.refusals[held[REFUSAL_KEY]["refusal_id"]]
    assert refusal.kind.value == "needs_check"
    assert refusal.url == "https://shop.test/"
    assert present(refusal.permit).page == "page-1"
    assert reply["error"]["message"] == f"{refusal.summary}: needs_check"
    assert running.event["warnings"][0]["browser"]["reason"] == refusal.summary


async def test_page_javascript_on_a_page_holding_a_typed_secret_never_reaches_the_engine(
    running: _Proxy,
) -> None:
    running.session.secret_documents.add(SecretDocument("frame-1", "loader-1"))
    running.mux.responses["Page.getFrameTree"] = {
        "frameTree": {"frame": {"id": "frame-1", "loaderId": "loader-1"}}
    }
    running.mux.evaluations[URL_SCRIPT] = {"result": {"value": "https://shop.test/"}}
    running.client.send({**_WRITE, "params": {"expression": "pw.value.length"}})

    reply = await running.client.next_frame()

    held = json.loads(reply["error"]["data"])[REFUSAL_KEY]
    assert held["summary"] == SECRET_PAGE_READ
    assert reply["error"]["message"] == f"{SECRET_PAGE_READ}: {held['kind']}"
    assert running.event["warnings"][0]["browser"]["reason"] == SECRET_PAGE_READ
    assert running.mux.exchanged == []


async def test_the_sandbox_reads_its_own_downloads_off_the_host(running: _Proxy) -> None:
    downloads = SessionDownloads(cast(Any, running.mux), _OWN)
    await downloads.allow()
    (allowed,) = running.mux.params_for("Browser.setDownloadBehavior")
    (Path(present(allowed)["downloadPath"]) / "g1").write_bytes(b"abc")
    running.session.downloads = downloads
    running.mux.emit(
        {"method": DOWNLOAD_BEGINS, "params": {"guid": "g1", "suggestedFilename": "a.pdf"}},
        {"method": DOWNLOAD_PROGRESS, "params": {"guid": "g1", "state": "completed"}},
    )

    running.client.send({"id": 1, "method": DOWNLOADS_METHOD})
    running.client.send(
        {"id": 2, "method": DOWNLOAD_PART_METHOD, "params": {"id": "g1", "offset": 1}}
    )
    replies = {reply["id"]: reply for reply in [await running.client.next_frame() for _ in "12"]}

    # The events themselves name every user's downloads: neither reached the client.
    assert replies[1]["result"] == {
        "downloads": [{"id": "g1", "name": "a.pdf", "size": 3, "state": "completed"}]
    }
    assert replies[2]["result"] == {"data": "YmM="}
    downloads.drop()


@pytest.mark.parametrize(
    ("allowed", "params", "why"),
    [
        pytest.param(False, {}, "downloads are not available in this browser", id="another engine"),
        pytest.param(
            True, {"id": "g9"}, "no finished download of this session has that id", id="unknown"
        ),
        pytest.param(
            True,
            {"offset": "x"},
            "no finished download of this session has that id",
            id="malformed",
        ),
    ],
)
async def test_a_download_the_session_does_not_have_is_refused(
    running: _Proxy, allowed: bool, params: dict[str, Any], why: str
) -> None:
    downloads = SessionDownloads(cast(Any, running.mux), _OWN)
    running.session.downloads = downloads if allowed else None
    running.client.send({"id": 1, "method": DOWNLOAD_PART_METHOD, "params": params})

    reply = await running.client.next_frame()

    assert (reply["id"], reply["error"]["message"]) == (1, why)
    downloads.drop()


async def test_an_approved_file_is_kept_with_its_session(running: _Proxy) -> None:
    running.mux.responses["DOM.describeNode"] = {"node": {"backendNodeId": 7}}
    running.mux.responses["Runtime.callFunctionOn"] = {"result": {"value": []}}
    running.mux.evaluations[URL_SCRIPT] = {"result": {"value": "https://shop.test/"}}
    part = {"id": 1, "method": FILE_PART_METHOD, "params": {"data": "Y3Y="}}
    attach = {
        "id": 2,
        "method": ATTACH_FILE_METHOD,
        "sessionId": "page-1",
        "params": {"objectId": "o1", "name": "cv.pdf"},
    }
    running.client.send(part)
    assert await running.client.next_frame() == {"id": 1, "result": {"held": 2}}
    running.client.send(attach)
    held = json.loads((await running.client.next_frame())["error"]["data"])[REFUSAL_KEY]
    running.session.gate.permit(held["refusal_id"])

    running.client.send(part)
    await running.client.next_frame()
    running.client.send(attach)
    await running.client.next_frame()

    (sent,) = running.mux.exchanged
    assert sent["params"]["files"] == running.session.files.paths(["cv.pdf"])
    running.session.files.drop()


_RELEASE = {"method": "Input.dispatchKeyEvent", "params": {"type": "keyUp", "key": "a"}}


def _batch(*commands: Any) -> dict[str, Any]:
    return {
        "id": 50,
        "method": BATCH_METHOD,
        "sessionId": "page-1",
        "params": {"commands": list(commands)},
    }


async def test_a_batch_runs_each_command_on_the_page_it_was_sent_to_and_answers_once(
    running: _Proxy,
) -> None:
    running.mux.exchange_replies = [{"id": 900, "result": {}}, {"id": 901, "result": {"n": 2}}]
    running.client.send(_batch(_RELEASE, {**_RELEASE, "sessionId": "frame-9"}))

    reply = await running.client.next_frame()

    assert reply == {"id": 50, "result": {"replies": [{"result": {}}, {"result": {"n": 2}}]}}
    assert [frame.get("sessionId") for frame in running.mux.exchanged] == ["page-1", "frame-9"]
    assert [frame["method"] for frame in running.mux.exchanged] == [_RELEASE["method"]] * 2
    assert running.mux.exchanged[0]["params"] == _RELEASE["params"]


async def test_a_batch_stops_at_the_first_command_that_fails(running: _Proxy) -> None:
    failed = {"error": {"code": -32000, "message": "No node"}}
    running.mux.exchange_replies = [failed]
    running.client.send(_batch(_RELEASE, _RELEASE))

    reply = await running.client.next_frame()

    assert reply == {"id": 50, "result": {"replies": [failed]}}
    assert len(running.mux.exchanged) == 1


@pytest.mark.parametrize(
    ("params", "message"),
    [
        (
            {"commands": [{"method": "Page.navigate", "params": {"url": "https://x.test"}}]},
            "Page.navigate cannot run in a batch",
        ),
        ({"commands": "click"}, f"{BATCH_METHOD} needs a list of commands"),
    ],
)
async def test_a_batch_carrying_what_it_may_not_is_refused_without_reaching_the_engine(
    running: _Proxy, params: dict[str, Any], message: str
) -> None:
    running.client.send({"id": 51, "method": BATCH_METHOD, "params": params})

    reply = await running.client.next_frame()

    error = reply if "error" in reply else reply["result"]["replies"][0]
    assert reply["id"] == 51
    assert error["error"]["message"] == message
    assert running.mux.exchanged == []


async def test_ok_to_an_open_confirm_dialog_is_held_for_the_user(running: _Proxy) -> None:
    running.mux.emit(
        {
            "method": "Page.javascriptDialogOpening",
            "sessionId": "page-1",
            "params": {"type": "confirm", "message": "Delete?"},
        }
    )
    await running.client.next_frame()
    running.client.send(
        {
            "id": 12,
            "method": "Page.handleJavaScriptDialog",
            "sessionId": "page-1",
            "params": {"accept": True},
        }
    )

    reply = await running.client.next_frame()

    held = json.loads(reply["error"]["data"])
    refusal = running.session.gate.refusals[held[REFUSAL_KEY]["refusal_id"]]
    assert reply["id"] == 12
    assert reply["error"]["message"] == f"{refusal.summary}: {refusal.kind.value}"
    assert running.event["warnings"][0]["browser"]["reason"] == refusal.summary
    assert running.mux.exchanged == []


async def test_a_gated_command_still_running_when_the_client_leaves_is_cancelled(
    running: _Proxy,
) -> None:
    running.mux.answer = asyncio.Event()
    running.client.send(_WRITE)
    await running.mux.exchange_started.wait()

    await running.stop()

    assert running.mux.cancelled == 1


async def test_a_dialog_a_batch_command_opens_answers_the_batch_and_stops_it(
    running: _Proxy,
) -> None:
    running.mux.answer = asyncio.Event()
    running.client.send(_batch(_RELEASE, _RELEASE))
    await running.mux.exchange_started.wait()

    running.mux.emit(
        {
            "method": "Page.javascriptDialogOpening",
            "sessionId": "page-1",
            "params": {"type": "alert", "message": "Saved"},
        }
    )
    frames = [await running.client.next_frame(), await running.client.next_frame()]
    running.mux.answer.set()

    reply = next(frame for frame in frames if frame.get("id") == 50)
    assert reply["result"] == {"replies": [{"dialog": {"type": "alert", "message": "Saved"}}]}
    assert len(running.mux.exchanged) == 1


def test_a_secret_gaia_typed_is_masked_in_the_url_encoded_form_a_request_carries() -> None:
    frame: JsonValue = {"params": {"request": {"url": "https://x.test/in?pw=p%40ss+w0rd"}}}

    masked = json.dumps(without_secrets(frame, {"p@ss w0rd"}))

    assert "p%40ss" not in masked


@pytest.mark.parametrize(
    "method", ["Network.requestWillBeSentExtraInfo", "Network.responseReceivedExtraInfo"]
)
def test_raw_request_and_response_headers_never_reach_the_sandbox(method: str) -> None:
    """Their headers carry the context's cookies, HttpOnly ones included."""
    event = {"method": method, "params": {"headers": {"Cookie": "session=s3cret"}}}

    assert filter_downstream(event, _OWN, set()) is None


def test_a_request_body_never_reaches_the_sandbox() -> None:
    """A sign-in posts the typed password in its body, in encodings no mask can list (base64)."""
    event = {
        "method": "Network.requestWillBeSent",
        "params": {
            "request": {
                "url": "https://x.test/login",
                "method": "POST",
                "hasPostData": True,
                "postData": "pw=hunter2",
                "postDataEntries": [{"bytes": "cHc9aHVudGVyMg=="}],
            }
        },
    }

    forwarded = filter_downstream(copy.deepcopy(event), _OWN, set())

    assert forwarded is not None
    request = forwarded["params"]["request"]
    assert "postData" not in request
    assert "postDataEntries" not in request
    assert request["url"] == "https://x.test/login"


def test_a_request_with_no_body_reaches_the_sandbox_whole() -> None:
    event = {
        "method": "Network.requestWillBeSent",
        "params": {"request": {"url": "https://x.test/", "method": "GET"}},
    }

    assert filter_downstream(copy.deepcopy(event), _OWN, set()) == event


def test_auto_attach_across_the_browser_never_pauses_other_sessions_pages() -> None:
    """Sessionless, it reaches every tenant's new page: paused there, nobody would resume it."""
    browser_wide = {
        "id": 6,
        "method": "Target.setAutoAttach",
        "params": {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True},
    }
    on_page = {**copy.deepcopy(browser_wide), "sessionId": "page-1"}

    assert rewrite_upstream(browser_wide, _OWN, set())["params"]["waitForDebuggerOnStart"] is False
    assert rewrite_upstream(on_page, _OWN, set())["params"]["waitForDebuggerOnStart"] is True


def test_a_client_never_stops_the_host_hearing_of_new_windows() -> None:
    stop = {"id": 7, "method": "Target.setDiscoverTargets", "params": {"discover": False}}

    assert rewrite_upstream(stop, _OWN, set())["params"] == {"discover": True}


def _mouse(event: str, x: float, y: float, session: str = "page-1") -> dict[str, Any]:
    return {
        "method": "Input.dispatchMouseEvent",
        "sessionId": session,
        "params": {"type": event, "x": x, "y": y},
    }


async def test_where_the_agent_points_and_clicks_is_noted_on_the_session(running: _Proxy) -> None:
    running.client.send({"id": 60, **_mouse("mouseMoved", 120, 340)})
    await running.client.next_frame()
    assert running.session.pointer == AgentPointer(x=120, y=340, clicks=0)

    running.mux.exchange_replies = [{"id": 1, "result": {}}] * 2
    running.client.send({"id": 61, **_mouse("mouseMoved", 200, 50)})
    await running.client.next_frame()
    running.client.send({"id": 62, **_mouse("mouseReleased", 200, 50)})
    await running.client.next_frame()

    assert running.session.pointer == AgentPointer(x=200, y=50, clicks=0)


async def test_a_batched_click_moves_the_pointer_and_counts_one_click(running: _Proxy) -> None:
    running.mux.exchange_replies = [{"id": 1, "result": {}}] * 3
    running.client.send(
        _batch(_mouse("mouseMoved", 30, 40), _mouse("mouseReleased", 30, 40), _RELEASE)
    )

    await running.client.next_frame()

    assert running.session.pointer == AgentPointer(x=30, y=40, clicks=0)


async def test_each_press_is_counted_so_a_viewer_can_pulse_a_click(running: _Proxy) -> None:
    running.client.send({"id": 64, **_mouse("mousePressed", 15, 25)})
    await running.client.next_frame()
    running.client.send({"id": 65, **_mouse("mousePressed", 15, 25)})
    await running.client.next_frame()

    assert running.session.pointer == AgentPointer(x=15, y=25, clicks=2)


async def test_a_mouse_command_the_engine_rejects_never_moves_the_pointer(running: _Proxy) -> None:
    running.mux.exchange_replies = [{"id": 1, "error": {"code": -32000, "message": "No node"}}]
    running.client.send({"id": 66, **_mouse("mouseMoved", 9, 9)})
    await running.client.next_frame()

    assert running.session.pointer is None
