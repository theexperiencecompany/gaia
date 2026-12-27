"""The browser-host HTTP and websocket API, driven through the real FastAPI app.

The host behind it is a stub, so this proves the route contract a caller sees:
status codes, the one error table every route shares, the caller's deadline,
the websocket URLs it hands out and who may open them.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
import os
import signal
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient
import pytest

from app.browser_host import server as server_mod
from app.browser_host.cdp_mux import CdpCommandError, CdpConnectionClosed, CDPTimeoutError
from app.browser_host.gate_records import GateRecord, PermitAction, PermitKey, Refusal
from app.browser_host.host import AtCapacityError, EngineUnresponsiveError, SessionNotFoundError
from app.browser_host.sandbox_wire import RefusalKind
from app.browser_host.wire import (
    BrowserHolder,
    ConflictReason,
    HealthResponse,
    RefusalInfo,
    SessionInfo,
)
from app.config.browser_host_settings import browser_host_settings
from app.constants.browser import (
    BROWSER_HOST_DEADLINE_HEADER,
    BROWSER_SESSION_LEASE_MAX_SECONDS,
    BrowserEngine,
    HostAdmissionRefusal,
    IrreversibleKind,
)
from shared.py.wide_events import log
from tests.helpers import last_await

pytestmark = pytest.mark.unit

_KEY = "k" * 32
_CDP_TOKEN = "cdp-token"
_LIVE_TOKEN = "live-token"
_TOKENS = {"/cdp/s1": _CDP_TOKEN, "/live/s1": _LIVE_TOKEN}
_INFO = SessionInfo(session_id="s1", live=True, url="https://example.com", title="Example")


class _HostStub:
    """A BrowserHost-shaped object whose I/O seams are mocks."""

    def __init__(self) -> None:
        # The engine the session really runs on, which the client learns from the host.
        self.create_context = AsyncMock(
            return_value=MagicMock(
                session_id="s1",
                cdp_token=_CDP_TOKEN,
                live_token=_LIVE_TOKEN,
                engine=MagicMock(kind=BrowserEngine.CHROMIUM),
            )
        )
        self.dispose_context = AsyncMock(return_value={"cookies": [], "origins": []})
        self.read_storage_state = AsyncMock(return_value={"cookies": [{"name": "sid"}]})
        self.session_info = AsyncMock(return_value=_INFO)
        self.healthz = AsyncMock(
            return_value=HealthResponse(ok=True, sessions=0, engine_up=True, cdp_responsive=True)
        )
        self.renew_lease = MagicMock()
        self.give_browser = AsyncMock()
        self.note_cell = MagicMock()
        self.get = MagicMock(return_value=None)
        self.start = AsyncMock()
        self.stop = AsyncMock()
        self.failed = False

    def session(self, session_id: str) -> MagicMock:
        """Raise as BrowserHost.session does when get finds nothing."""
        found = self.get(session_id)
        if found is None:
            raise SessionNotFoundError(session_id)
        return found


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> _HostStub:
    stub = _HostStub()
    monkeypatch.setattr(server_mod, "_host", stub)
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_URL", "http://bh:8930")
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_KEY", _KEY)
    monkeypatch.setattr(browser_host_settings, "BROWSER_ENGINE", BrowserEngine.CHROMIUM)
    return stub


@pytest.fixture
def client(host: _HostStub) -> Iterator[TestClient]:
    with TestClient(server_mod.app, headers={"X-Host-Key": _KEY}) as c:
        yield c


def _event(loguru: MagicMock) -> dict[str, Any]:
    event: dict[str, Any] = loguru.bind.call_args.kwargs
    return event


# --- the REST surface ---


def test_a_created_session_comes_back_as_websocket_urls_carrying_its_own_token(
    client: TestClient, host: _HostStub
) -> None:
    resp = client.post(
        "/sessions", json={"storage_state": {"cookies": [], "origins": []}, "user_id": "u1"}
    )

    assert resp.status_code == 200
    assert resp.json() == {
        "session_id": "s1",
        "cdp_ws": f"ws://bh:8930/cdp/s1?token={_CDP_TOKEN}",
        "live_ws": f"ws://bh:8930/live/s1?token={_LIVE_TOKEN}",
        "engine": "chromium",
    }
    assert last_await(host.create_context).args == ({"cookies": [], "origins": []}, "u1")


def test_the_sandbox_reaches_the_cdp_route_at_its_own_address_and_the_live_view_stays_internal(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_SANDBOX_URL", "https://cdp.example")

    created = client.post("/sessions", json={}).json()

    assert created["cdp_ws"] == f"wss://cdp.example/cdp/s1?token={_CDP_TOKEN}"
    assert created["live_ws"] == f"ws://bh:8930/live/s1?token={_LIVE_TOKEN}"


def test_a_create_refused_at_capacity_is_a_429_whose_event_names_the_gate(
    client: TestClient, host: _HostStub
) -> None:
    host.create_context.side_effect = AtCapacityError(
        HostAdmissionRefusal.MEMORY,
        used_mb=900.0,
        limit_mb=1000.0,
        projected_mb=1100.0,
        sessions=3,
        pending=1,
    )
    with patch("shared.py.wide_events._loguru") as loguru:
        resp = client.post("/sessions", json={"storage_state": None})

    event = _event(loguru)
    assert resp.status_code == 429
    assert resp.json() == {"detail": "at_capacity"}
    [warning] = event["warnings"]
    assert "at capacity" in warning["msg"]
    assert warning["browser"] == {
        "admission": "memory",
        "used_mb": 900.0,
        "limit_mb": 1000.0,
        "projected_mb": 1100.0,
        "sessions": 3,
        "pending": 1,
    }
    assert (event["reason"], event["engine"]) == ("at_capacity", "chromium")
    assert event["browser"] == {
        "operation": "create",
        "admission": "memory",
        "used_mb": 900.0,
        "limit_mb": 1000.0,
        "projected_mb": 1100.0,
        "sessions": 3,
        "pending": 1,
    }


def test_a_dispose_returns_the_state_to_save(client: TestClient, host: _HostStub) -> None:
    resp = client.delete("/sessions/abc")

    assert resp.json() == {"storage_state": {"cookies": [], "origins": []}}
    host.dispose_context.assert_awaited_once_with("abc")


def test_the_storage_state_of_an_open_session_is_read_without_disposing_it(
    client: TestClient, host: _HostStub
) -> None:
    with patch("shared.py.wide_events._loguru") as loguru:
        resp = client.get("/sessions/abc/storage-state")

    assert resp.json() == {"storage_state": {"cookies": [{"name": "sid"}]}}
    host.read_storage_state.assert_awaited_once_with("abc")
    host.dispose_context.assert_not_awaited()
    assert _event(loguru)["browser"] == {"session_id": "abc", "operation": "read_storage_state"}


def test_info_returns_the_page(client: TestClient, host: _HostStub) -> None:
    info = client.get("/sessions/abc").json()
    assert info == _INFO.model_dump()
    host.session_info.assert_awaited_once_with("abc")


def test_a_renewed_lease_is_acknowledged(client: TestClient, host: _HostStub) -> None:
    with patch("shared.py.wide_events._loguru") as loguru:
        resp = client.post("/sessions/abc/lease", json={"seconds": 1890})

    assert resp.status_code == 204
    host.renew_lease.assert_called_once_with("abc", 1890.0)
    assert _event(loguru)["browser"] == {"session_id": "abc", "operation": "lease"}


@pytest.mark.parametrize("holder", list(BrowserHolder))
def test_the_browser_is_given_to_whoever_the_api_names(
    client: TestClient, host: _HostStub, holder: BrowserHolder
) -> None:
    session = MagicMock(session_id="abc")
    host.get.return_value = session

    assert client.post("/sessions/abc/holder", json={"holder": holder}).status_code == 204

    host.give_browser.assert_awaited_once_with(session, holder)


@pytest.mark.parametrize("seconds", [135, 0])
def test_a_running_cell_is_noted_and_its_end_too(
    client: TestClient, host: _HostStub, seconds: int
) -> None:
    with patch("shared.py.wide_events._loguru") as loguru:
        resp = client.put("/sessions/abc/cell", json={"seconds": seconds})

    assert resp.status_code == 204
    host.note_cell.assert_called_once_with("abc", float(seconds))
    assert _event(loguru)["browser"] == {"session_id": "abc", "operation": "cell"}


def test_a_cell_cannot_run_for_negative_time(client: TestClient, host: _HostStub) -> None:
    assert client.put("/sessions/abc/cell", json={"seconds": -1}).status_code == 422
    host.note_cell.assert_not_called()


_NOT_FOUND = (404, "session_not_found", "session not found")
_UNRESPONSIVE = (503, "engine_unresponsive", "browser engine unresponsive")


@pytest.mark.parametrize(
    ("raised", "answer"),
    [
        (SessionNotFoundError("abc"), _NOT_FOUND),
        (CdpConnectionClosed("closed"), _NOT_FOUND),
        (EngineUnresponsiveError("abc"), _UNRESPONSIVE),
        (CDPTimeoutError("Storage.getCookies"), _UNRESPONSIVE),
        (
            CdpCommandError({"message": "x"}),
            (502, "engine_refused", "browser engine refused the request"),
        ),
    ],
)
@pytest.mark.parametrize(
    "route",
    [
        ("DELETE /sessions/abc", "dispose_context", "delete"),
        ("GET /sessions/abc", "session_info", "get"),
    ],
)
def test_every_route_answers_a_failure_from_one_table(
    client: TestClient,
    host: _HostStub,
    raised: Exception,
    answer: tuple[int, str, str],
    route: tuple[str, str, str],
) -> None:
    status, reason, detail = answer
    call, stub, operation = route
    getattr(host, stub).side_effect = raised
    method, path = call.split(" ")
    with patch("shared.py.wide_events._loguru") as loguru:
        resp = client.request(method, path)

    event = _event(loguru)
    assert resp.status_code == status
    assert resp.json() == {"detail": detail}
    assert event["reason"] == reason
    assert event["error_type"] == type(raised).__name__
    assert event["status_code"] == status
    assert event["browser"] == {"session_id": "abc", "operation": operation}


def test_a_lease_for_a_gone_session_is_a_404(client: TestClient, host: _HostStub) -> None:
    host.renew_lease.side_effect = SessionNotFoundError("gone")

    assert client.post("/sessions/gone/lease", json={"seconds": 90}).status_code == 404


def test_an_unknown_refusal_of_a_live_session_is_a_conflict_not_a_gone_session(
    client: TestClient, host: _HostStub
) -> None:
    host.get.return_value = MagicMock(gate=MagicMock(refusals={}))

    resp = client.get("/sessions/s1/refusals/nope")

    assert (resp.status_code, resp.json()) == (409, {"detail": "refusal_not_found"})


@pytest.mark.parametrize(
    "permit", [PermitKey("page", PermitAction.CLICK, "42"), None], ids=["permittable", "never"]
)
def test_a_held_refusal_reads_back_as_the_gate_recorded_it(
    client: TestClient, host: _HostStub, permit: PermitKey | None
) -> None:
    held = Refusal(
        refusal_id="r1",
        kind=RefusalKind.NEEDS_APPROVAL,
        summary='Click "Pay"',
        url="https://shop.test/pay",
        final=IrreversibleKind.PAY,
        user_only=None,
        code="pay()",
        permit=permit,
    )
    host.get.side_effect = lambda session_id: (
        MagicMock(gate=MagicMock(refusals={"r1": held})) if session_id == "s1" else None
    )

    resp = client.get("/sessions/s1/refusals/r1")

    assert RefusalInfo.model_validate(resp.json()) == RefusalInfo(
        refusal_id="r1",
        kind=RefusalKind.NEEDS_APPROVAL,
        summary='Click "Pay"',
        url="https://shop.test/pay",
        final=IrreversibleKind.PAY,
        user_only=None,
        code="pay()",
        permittable=permit is not None,
    )


@pytest.mark.parametrize(
    ("kind", "status_code"),
    [(RefusalKind.NEEDS_CHECK, 204), (RefusalKind.NEEDS_APPROVAL, 409)],
    ids=["held-for-a-check", "already-final"],
)
def test_a_verdict_turns_only_held_javascript_into_a_step_awaiting_approval(
    client: TestClient, host: _HostStub, kind: RefusalKind, status_code: int
) -> None:
    gate = GateRecord()
    held = gate.refuse(kind, "Runs page JavaScript", code="pay()")
    host.get.side_effect = lambda session_id: (
        MagicMock(session_id="s1", gate=gate) if session_id == "s1" else None
    )

    resp = client.post(
        f"/sessions/s1/refusals/{held.refusal_id}/verdict",
        json={"final": "pay", "summary": "Pays $20"},
    )

    assert resp.status_code == status_code
    judged = gate.refusals[held.refusal_id]
    if status_code == 204:
        assert (judged.kind, judged.final, judged.summary) == (
            RefusalKind.NEEDS_APPROVAL,
            IrreversibleKind.PAY,
            "Pays $20",
        )
    else:
        assert resp.json() == {"detail": ConflictReason.NOT_JUDGEABLE}
        assert judged == held


def test_a_refusal_of_a_gone_session_is_the_tables_404(client: TestClient, host: _HostStub) -> None:
    host.get.return_value = None

    resp = client.get("/sessions/gone/refusals/r1")

    assert (resp.status_code, resp.json()) == (404, {"detail": "session not found"})


def test_healthz_is_503_when_the_engine_does_not_answer(
    client: TestClient, host: _HostStub, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = MagicMock()
    monkeypatch.setattr(log, "set", recorded)
    assert client.get("/healthz").json() == {
        "ok": True,
        "sessions": 0,
        "engine_up": True,
        "cdp_responsive": True,
    }
    host.healthz.return_value = HealthResponse(
        ok=False, sessions=2, engine_up=True, cdp_responsive=False
    )
    assert client.get("/healthz").status_code == 503
    recorded.assert_called_with(browser={"operation": "healthz", "session_id": ""})


# --- the caller's deadline ---


def test_work_that_outlives_the_callers_deadline_is_given_up_with_a_504(
    client: TestClient, host: _HostStub
) -> None:
    async def _never_finishes(_session_id: str) -> None:
        await asyncio.Event().wait()

    host.dispose_context.side_effect = _never_finishes

    with patch("shared.py.wide_events._loguru") as loguru:
        resp = client.delete("/sessions/abc", headers={"X-Host-Deadline": "1.05"})

    assert resp.status_code == 504
    assert resp.json() == {"detail": "the caller's deadline passed"}
    assert _event(loguru)["reason"] == "deadline_exceeded"


def test_work_inside_the_deadline_answers_normally(client: TestClient, host: _HostStub) -> None:
    resp = client.delete("/sessions/abc", headers={"X-Host-Deadline": "15"})

    assert resp.status_code == 200


async def test_the_deadline_keeps_back_a_second_for_the_answer_to_travel() -> None:
    request = MagicMock(headers={"X-Host-Deadline": "1.0"})

    async def _one_yield() -> str:
        await asyncio.sleep(0)
        return "answered"

    with pytest.raises(server_mod._DeadlineExceeded) as late:
        await server_mod._within_deadline(request, _one_yield)
    assert late.value.args == ("deadline of 1.0s passed",)


async def test_a_timeout_of_the_works_own_is_not_the_callers_deadline() -> None:
    request = MagicMock(headers={"X-Host-Deadline": "15"})

    async def _own_timeout() -> None:
        raise TimeoutError

    with pytest.raises(TimeoutError):
        await server_mod._within_deadline(request, _own_timeout)


async def test_without_a_deadline_the_work_runs_unbounded() -> None:
    request = MagicMock(headers={})

    async def _answer() -> int:
        return 7

    assert await server_mod._within_deadline(request, _answer) == 7


# --- the host key ---


_HTTP_ROUTES = [
    (method.upper(), path)
    for path, operations in server_mod.app.openapi()["paths"].items()
    for method in operations
]


@pytest.mark.parametrize(
    ("method", "path"), _HTTP_ROUTES, ids=[f"{m} {p}" for m, p in _HTTP_ROUTES]
)
def test_every_http_route_refuses_a_call_without_the_host_key(
    host: _HostStub, method: str, path: str
) -> None:
    with TestClient(server_mod.app) as c:
        resp = c.request(method, path.replace("{session_id}", "s1").replace("{refusal_id}", "r1"))

    assert resp.status_code == 401, resp.text


@pytest.mark.parametrize("sent", [None, "", "wrong"])
def test_a_rest_call_without_the_host_key_is_refused_and_leaves_a_trail(
    host: _HostStub, sent: str | None
) -> None:
    headers = {} if sent is None else {"X-Host-Key": sent}
    with TestClient(server_mod.app) as c, patch("shared.py.wide_events._loguru") as loguru:
        resp = c.delete("/sessions/s1", headers=headers)

    event = _event(loguru)
    assert resp.status_code == 401
    assert resp.json() == {"detail": "missing or invalid host key"}
    assert (event["task"], event["method"], event["path"]) == (
        "browser_host_request",
        "DELETE",
        "/sessions/s1",
    )
    assert event["reason"] == "invalid_host_key"
    host.dispose_context.assert_not_awaited()


@pytest.mark.parametrize(("env", "allowed"), [("development", True), ("production", False)])
def test_an_unkeyed_host_serves_only_outside_production(
    monkeypatch: pytest.MonkeyPatch, env: str, allowed: bool
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_KEY", None)
    monkeypatch.setattr(browser_host_settings, "ENV", env)

    assert server_mod._key_valid(None) is allowed
    assert server_mod._key_valid("anything") is allowed


def test_a_configured_key_must_match_exactly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_KEY", _KEY)

    assert server_mod._key_valid(_KEY) is True
    assert server_mod._key_valid(_KEY[:-1]) is False
    assert server_mod._key_valid(None) is False


# --- the websockets ---


def _live_session(host: _HostStub) -> MagicMock:
    session = MagicMock(cdp_token=_CDP_TOKEN, live_token=_LIVE_TOKEN)
    host.get.return_value = session
    return session


@pytest.mark.parametrize(
    ("path", "runner", "operation"),
    [("/cdp/s1", "run_cdp_proxy", "cdp_ws"), ("/live/s1", "run_live_view", "live_ws")],
)
def test_a_socket_with_its_sessions_token_is_bridged(
    client: TestClient, host: _HostStub, path: str, runner: str, operation: str
) -> None:
    session = _live_session(host)
    bridge = AsyncMock()

    with (
        patch.object(server_mod, runner, bridge),
        client.websocket_connect(f"{path}?token={_TOKENS[path]}"),
    ):
        pass

    host_arg, session_arg, socket_arg = last_await(bridge).args
    assert (host_arg, session_arg) == (host, session)
    assert socket_arg.url.path == path
    host.get.assert_called_with("s1")


@pytest.mark.parametrize(("path", "operation"), [("/cdp/s1", "cdp_ws"), ("/live/s1", "live_ws")])
def test_a_socket_for_a_gone_session_closes_4404(
    client: TestClient, path: str, operation: str
) -> None:
    with patch("shared.py.wide_events._loguru") as loguru:
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect(f"{path}?token={_TOKENS[path]}"):
                pass

    event = _event(loguru)
    assert closed.value.code == 4404
    assert (event["task"], event["engine"]) == ("browser_host_ws", "chromium")
    assert event["browser"] == {"operation": operation, "session_id": "s1"}
    assert event["reason"] == "session_not_found"


def test_the_page_runs_only_while_its_live_view_is_open(
    client: TestClient, host: _HostStub
) -> None:
    held = _live_session(host).watched.return_value
    held_during_view: list[bool] = []

    async def view(*_: object) -> None:
        held_during_view.append(held.__enter__.called and not held.__exit__.called)

    with (
        patch.object(server_mod, "run_live_view", view),
        client.websocket_connect(f"/live/s1?token={_LIVE_TOKEN}"),
    ):
        pass

    assert held_during_view == [True]
    held.__exit__.assert_called_once()


@pytest.mark.parametrize(("session_ended", "code"), [(True, 4404), (False, 1000)])
def test_a_live_view_ended_by_its_session_closing_tells_the_viewer_it_is_gone(
    client: TestClient, host: _HostStub, session_ended: bool, code: int
) -> None:
    session = _live_session(host)
    registered = {"s1": session}
    host.get.side_effect = registered.get

    async def view(*_: object) -> None:
        # Teardown takes the session off the registry before its page and connection go.
        if session_ended:
            registered.clear()

    with (
        patch.object(server_mod, "run_live_view", view),
        client.websocket_connect(f"/live/s1?token={_LIVE_TOKEN}") as viewer,
        pytest.raises(WebSocketDisconnect) as closed,
    ):
        viewer.receive_text()

    assert closed.value.code == code


@pytest.mark.parametrize(
    ("path", "query"),
    [
        (path, query)
        for path in ("/cdp/s1", "/live/s1")
        for query in ("", "?token=", "?token=other", f"?hk={_KEY}")
    ]
    + [("/live/s1", f"?token={_CDP_TOKEN}"), ("/cdp/s1", f"?token={_LIVE_TOKEN}")],
)
def test_a_socket_without_its_sessions_token_closes_4401_even_with_the_host_key(
    client: TestClient, host: _HostStub, path: str, query: str
) -> None:
    _live_session(host)
    with patch("shared.py.wide_events._loguru") as loguru:
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect(f"{path}{query}"):
                pass

    assert closed.value.code == 4401
    assert _event(loguru)["reason"] == "invalid_session_token"


def test_a_socket_opened_from_a_web_page_is_refused_even_with_its_token(
    client: TestClient, host: _HostStub, monkeypatch: pytest.MonkeyPatch
) -> None:
    _live_session(host)
    warning = MagicMock()
    monkeypatch.setattr(log, "warning", warning)
    with patch("shared.py.wide_events._loguru") as loguru:
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect(
                f"/live/s1?token={_LIVE_TOKEN}", headers={"origin": "https://evil.example"}
            ):
                pass

    assert closed.value.code == 4401
    assert _event(loguru)["reason"] == "invalid_session_token"
    assert "cross-origin" in warning.call_args.args[0]


@pytest.mark.parametrize(
    ("origin", "allowed"),
    [
        (None, True),
        ("http://localhost", True),
        ("http://127.0.0.1:3000/path", True),
        ("http://[::1]:8000", True),
        ("localhost:3000", True),
        ("https://evil.example", False),
        ("http://localhost.evil.example", False),
        ("null", False),
    ],
)
def test_only_a_loopback_origin_or_none_may_open_a_socket(
    origin: str | None, allowed: bool
) -> None:
    websocket = MagicMock(headers={} if origin is None else {"origin": origin})

    assert server_mod._ws_origin_allowed(websocket) is allowed


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        ("http://bh:8930", "ws://bh:8930/cdp/s1?token=t"),
        ("https://bh/", "wss://bh/cdp/s1?token=t"),
        ("http://bh:8930/PREFIX", "ws://bh:8930/PREFIX/cdp/s1?token=t"),
        ("http://proxy/http://inner", "ws://proxy/http://inner/cdp/s1?token=t"),
        ("https://proxy/https://inner", "wss://proxy/https://inner/cdp/s1?token=t"),
    ],
)
def test_a_websocket_url_is_the_hosts_address_upgraded(base: str, expected: str) -> None:
    assert server_mod._ws_url(base, "/cdp/s1", "t") == expected


# --- giving up for a restart ---


def test_a_host_that_lost_its_engine_for_good_shuts_its_process_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kill = MagicMock()
    monkeypatch.setattr(os, "kill", kill)

    server_mod._exit_for_restart()

    kill.assert_called_once_with(os.getpid(), signal.SIGTERM)


def test_whether_the_host_failed_is_the_hosts_own_word(host: _HostStub) -> None:
    assert server_mod.host_failed() is False
    host.failed = True
    assert server_mod.host_failed() is True


@pytest.mark.parametrize("seconds", [0, BROWSER_SESSION_LEASE_MAX_SECONDS + 1])
def test_a_lease_outside_what_a_record_can_promise_is_refused(
    client: TestClient, host: _HostStub, seconds: float
) -> None:
    resp = client.post("/sessions/abc/lease", json={"seconds": seconds})

    assert resp.status_code == 422
    host.renew_lease.assert_not_called()


def test_a_login_whose_page_is_not_public_is_refused_and_opens_nothing(
    client: TestClient, host: _HostStub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The engine sits beside internal services: a login must not be a way to point it at one."""
    opened = AsyncMock()
    monkeypatch.setattr(server_mod, "add_login", opened)
    refused = AsyncMock(return_value="resolves to 10.0.0.1")
    monkeypatch.setattr(server_mod, "refused_address", refused)
    host.get.return_value = MagicMock(session_id="abc")

    resp = client.post(
        "/sessions/abc/login",
        json={"url": "https://in.x.com/", "storage_state": {"cookies": [], "origins": []}},
    )

    assert (resp.status_code, resp.json()) == (409, {"detail": "address_not_public"})
    refused.assert_awaited_once_with("https://in.x.com/")
    opened.assert_not_awaited()


def test_a_login_is_added_to_the_page_the_session_shows_and_leaves_an_audit_entry(
    client: TestClient, host: _HostStub, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = MagicMock(session_id="abc", context_id="ctx")
    host.get.return_value = session
    asked: list[tuple[object, object, float]] = []

    @asynccontextmanager
    async def page(on: object, shown: object, *, timeout: float) -> AsyncGenerator[str]:
        asked.append((on, shown, timeout))
        yield "page-1"

    added = AsyncMock()
    monkeypatch.setattr(server_mod, "focused_page", page)
    monkeypatch.setattr(server_mod, "add_login", added)
    monkeypatch.setattr(server_mod, "refused_address", AsyncMock(return_value=None))
    state = {"cookies": [{"name": "sid", "value": "v", "domain": ".x.com"}], "origins": []}

    with patch("shared.py.wide_events._loguru") as loguru:
        resp = client.post(
            "/sessions/abc/login", json={"url": "https://x.com/", "storage_state": state}
        )

    assert resp.status_code == 204
    assert asked == [(host, session, 10.0)]
    added.assert_awaited_once_with(session.mux, "ctx", "page-1", "https://x.com/", state)
    event = _event(loguru)
    assert event["browser"] == {"session_id": "abc", "operation": "seed_login"}
    assert event["audit"] == [{"msg": "login added to a session", "session_id": "abc"}]


def test_adding_a_login_gives_up_when_its_caller_has(
    client: TestClient, host: _HostStub, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.get.return_value = MagicMock(session_id="abc")
    monkeypatch.setattr(server_mod, "refused_address", AsyncMock(return_value=None))
    monkeypatch.setattr(server_mod, "_DEADLINE_MARGIN_SECONDS", 0.0)

    @asynccontextmanager
    async def never(*_: object, **__: object) -> AsyncGenerator[str]:
        await asyncio.Event().wait()
        yield ""

    monkeypatch.setattr(server_mod, "focused_page", never)

    resp = client.post(
        "/sessions/abc/login",
        json={"url": "https://x.com/", "storage_state": {"cookies": [], "origins": []}},
        headers={BROWSER_HOST_DEADLINE_HEADER: "0.05"},
    )

    assert resp.status_code == 504
