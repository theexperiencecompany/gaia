"""Tests for the browser-host session lifecycle: open_host_session and release_host_session."""

from dataclasses import dataclass, fields
from typing import Any
from unittest.mock import AsyncMock

from playwright.sync_api import StorageState
import pytest

from app.constants.browser import (
    BROWSER_ENGINE_PROBE_TIMEOUT_SECONDS,
    BrowserEngine,
    EngineFailure,
)
from app.services.browser import session as session_mod
from app.services.browser.exceptions import BrowserUnavailableError
from app.services.browser.session import BrowserHostSession
from tests.unit.services.browser.conftest import FakeHostClient

# The host a session lives on; every host call must name it, primary or fallback.
_HOST = "http://browser-host:8930"


def _handle(session_id: str = "sess-1") -> BrowserHostSession:
    return BrowserHostSession(
        session_id=session_id,
        cdp_url="ws://cdp",  # NOSONAR
        host_url=_HOST,
        engine=BrowserEngine.CHROMIUM,
        live_ws=None,
        start_domain=None,
    )


class _FakeLog:
    """Records structured-logging calls so tests can pin exact fields."""

    def __init__(self) -> None:
        self.set_calls: list[dict[str, Any]] = []
        self.info_calls: list[tuple[str, dict[str, Any]]] = []
        self.warning_calls: list[tuple[str, dict[str, Any]]] = []

    def set(self, **kwargs: Any) -> None:
        self.set_calls.append(kwargs)

    def info(self, message: str, /, **kwargs: Any) -> None:
        self.info_calls.append((message, kwargs))

    def warning(self, message: str, /, **kwargs: Any) -> None:
        self.warning_calls.append((message, kwargs))


@pytest.fixture
def fake_log(monkeypatch: pytest.MonkeyPatch) -> _FakeLog:
    fl = _FakeLog()
    monkeypatch.setattr(session_mod, "log", fl)
    return fl


def _login_on(host: str, value: str) -> StorageState:
    """Return a browser's state after signing in on host, the cookie valued so a save shows whose it was."""
    return {
        "cookies": [{"name": "session", "value": value, "domain": host, "path": "/"}],
        "origins": [],
    }


@dataclass(frozen=True)
class _SessionFakes:
    """The login store the lifecycle talks to, as mocks a test asserts on."""

    load_storage_state: AsyncMock
    save_storage_state: AsyncMock
    refresh_storage_state: AsyncMock
    with_clearance: AsyncMock
    remember_clearance: AsyncMock


async def _no_clearance(_user_id: str, saved_login: StorageState | None) -> StorageState | None:
    return saved_login


def _make_session_fakes(monkeypatch: pytest.MonkeyPatch) -> _SessionFakes:
    fakes = _SessionFakes(
        load_storage_state=AsyncMock(return_value=None),
        save_storage_state=AsyncMock(),
        refresh_storage_state=AsyncMock(),
        with_clearance=AsyncMock(side_effect=_no_clearance),
        remember_clearance=AsyncMock(),
    )
    for fake in fields(fakes):
        monkeypatch.setattr(session_mod, fake.name, getattr(fakes, fake.name))
    return fakes


async def _round_trip(
    *, user_id: str = "u1", start_url: str | None = "https://x"
) -> BrowserHostSession:
    """Open a session and release it straight away, as a run that did nothing in between."""
    session = await session_mod.open_host_session(
        host_url=_HOST, user_id=user_id, start_url=start_url
    )
    await session_mod.release_host_session(session, user_id)
    return session


async def test_release_deletes_this_session_by_id(
    monkeypatch: pytest.MonkeyPatch,
    host_client: FakeHostClient,
) -> None:
    _make_session_fakes(monkeypatch)

    session = await _round_trip()

    assert session.session_id == "s1"
    assert host_client.deleted == [("s1", _HOST)]


async def test_domain_derived_from_start_url_feeds_storage_lookup(
    monkeypatch: pytest.MonkeyPatch,
    host_client: FakeHostClient,
) -> None:
    """Look up with host_of(start_url), not start_url itself."""
    fakes = _make_session_fakes(monkeypatch)

    await _round_trip(user_id="u42", start_url="https://Example.com/page")

    fakes.load_storage_state.assert_awaited_once_with("u42", "example.com")


async def test_none_start_url_looks_up_with_none_domain(
    monkeypatch: pytest.MonkeyPatch,
    host_client: FakeHostClient,
) -> None:
    fakes = _make_session_fakes(monkeypatch)

    await _round_trip(start_url=None)

    fakes.load_storage_state.assert_awaited_once_with("u1", None)


async def test_create_session_receives_the_loaded_storage_state(
    monkeypatch: pytest.MonkeyPatch,
    host_client: FakeHostClient,
) -> None:
    fakes = _make_session_fakes(monkeypatch)
    sentinel_state = {"cookies": ["loaded"]}
    fakes.load_storage_state.return_value = sentinel_state

    await _round_trip()

    assert host_client.created == [(sentinel_state, _HOST)]
    assert host_client.created_for == ["u1"]


async def test_checks_the_user_passed_are_seeded_and_kept_for_every_site_not_only_logins(
    monkeypatch: pytest.MonkeyPatch, host_client: FakeHostClient
) -> None:
    fakes = _make_session_fakes(monkeypatch)
    seeded: StorageState = {"cookies": [], "origins": []}
    fakes.with_clearance.side_effect = None
    fakes.with_clearance.return_value = seeded

    session = await _round_trip(user_id="u7", start_url="https://x")

    fakes.with_clearance.assert_awaited_once_with("u7", None)
    assert host_client.created == [(seeded, _HOST)]
    fakes.remember_clearance.assert_awaited_once_with("u7", host_client._state(session.session_id))
    fakes.save_storage_state.assert_not_awaited()


async def test_session_fields_are_mapped_from_the_host_response(
    monkeypatch: pytest.MonkeyPatch,
    host_client: FakeHostClient,
) -> None:
    """Map each BrowserHostSession field from the matching host attribute, not a swapped one."""
    _make_session_fakes(monkeypatch)
    host_client.ids = ["sid-x"]
    host_client.engine = BrowserEngine.OBSCURA

    session = await session_mod.open_host_session(
        host_url=_HOST, user_id="u1", start_url="https://x"
    )

    assert session.session_id == "sid-x"
    assert session.cdp_url == "ws://host/cdp/sid-x"
    assert session.host_url == _HOST
    assert session.engine is BrowserEngine.OBSCURA
    assert session.live_ws == "ws://host/live/sid-x"
    # A sign-in on a page with no URL of its own is saved under this site.
    assert session.start_domain == "x"


async def test_the_wide_event_names_the_session_this_request_created(
    monkeypatch: pytest.MonkeyPatch, host_client: FakeHostClient, fake_log: _FakeLog
) -> None:
    _make_session_fakes(monkeypatch)

    await _round_trip()

    assert {"browser": {"session_id": "s1", "operation": "create"}} in fake_log.set_calls


async def test_host_create_failure_skips_all_cleanup(
    monkeypatch: pytest.MonkeyPatch,
    host_client: FakeHostClient,
) -> None:
    """If the host never created a session, there is nothing to release: nothing may be deleted or saved."""
    fakes = _make_session_fakes(monkeypatch)
    host_client.create_errors["s1"] = BrowserUnavailableError("host unreachable")

    with pytest.raises(BrowserUnavailableError, match="host unreachable"):
        await session_mod.open_host_session(host_url=_HOST, user_id="u1", start_url="https://x")

    assert host_client.deleted == []
    fakes.save_storage_state.assert_not_awaited()


async def test_save_storage_state_called_with_user_domain_and_returned_state(
    monkeypatch: pytest.MonkeyPatch,
    host_client: FakeHostClient,
) -> None:
    """A run seeded from a saved login writes the rotated state back over it, never a new one."""
    fakes = _make_session_fakes(monkeypatch)
    returned_state = _login_on("foo.example.com", "returned")
    fakes.load_storage_state.return_value = {"cookies": ["seeded"]}
    host_client.states["s1"] = returned_state

    await _round_trip(user_id="u42", start_url="https://foo.example.com/x")

    fakes.refresh_storage_state.assert_awaited_once_with("u42", "foo.example.com", returned_state)
    fakes.save_storage_state.assert_not_awaited()


async def test_a_run_that_never_signed_in_saves_nothing(
    monkeypatch: pytest.MonkeyPatch, host_client: FakeHostClient
) -> None:
    """Regression: a wikipedia.org language cookie was kept as a saved login and answered the next task in German."""
    fakes = _make_session_fakes(monkeypatch)

    await _round_trip(start_url="https://www.wikipedia.org")

    fakes.save_storage_state.assert_not_awaited()


async def test_a_saved_login_the_site_asks_to_sign_in_over_again_is_not_overwritten(
    monkeypatch: pytest.MonkeyPatch,
    host_client: FakeHostClient,
) -> None:
    fakes = _make_session_fakes(monkeypatch)
    fakes.load_storage_state.return_value = {"cookies": ["seeded"]}

    session = await session_mod.open_host_session(
        host_url=_HOST, user_id="u1", start_url="https://foo.example.com/x"
    )
    assert session.seeded_domains == {"foo.example.com"}
    session.forget_login("https://foo.example.com/login")
    assert session.seeded_domains == set()
    await session_mod.release_host_session(session, "u1")

    fakes.save_storage_state.assert_not_awaited()


async def test_a_session_opened_with_no_saved_login_is_seeded_for_no_site(
    monkeypatch: pytest.MonkeyPatch,
    host_client: FakeHostClient,
) -> None:
    _make_session_fakes(monkeypatch)
    session = await session_mod.open_host_session(
        host_url=_HOST, user_id="u1", start_url="https://foo.example.com/x"
    )
    assert session.seeded_domains == set()


@pytest.mark.parametrize(
    ("chrome", "expected"),
    [("http://chrome-host", "http://chrome-host"), ("", "http://primary-host")],
)
def test_chrome_runs_on_its_own_host_when_one_is_set_else_on_the_primary(
    monkeypatch: pytest.MonkeyPatch, chrome: str, expected: str
) -> None:
    monkeypatch.setattr("app.services.browser.session.settings.BROWSER_CHROME_HOST_URL", chrome)
    monkeypatch.setattr(
        "app.services.browser.session.settings.BROWSER_HOST_URL", "http://primary-host"
    )
    assert session_mod.chrome_host_url() == expected


async def test_a_run_whose_login_takeover_completed_saves_its_state(
    monkeypatch: pytest.MonkeyPatch,
    host_client: FakeHostClient,
) -> None:
    fakes = _make_session_fakes(monkeypatch)
    returned_state = _login_on("x.com", "signed-in")
    host_client.states["s1"] = returned_state

    session = await session_mod.open_host_session(
        host_url=_HOST, user_id="u1", start_url="https://x.com"
    )
    session.mark_authenticated("https://x.com/home")
    await session_mod.release_host_session(session, "u1")

    fakes.save_storage_state.assert_awaited_once_with("u1", "x.com", returned_state)


async def test_a_sign_in_is_saved_for_the_site_it_happened_on_whatever_the_run_started_on(
    monkeypatch: pytest.MonkeyPatch,
    host_client: FakeHostClient,
) -> None:
    """Regression: a login was keyed on the start URL's domain, so a run with none saved nothing."""
    fakes = _make_session_fakes(monkeypatch)
    returned_state = _login_on("the-internet.herokuapp.com", "signed-in")
    host_client.states["s1"] = returned_state

    session = await session_mod.open_host_session(host_url=_HOST, user_id="u1")
    session.mark_authenticated("https://the-internet.herokuapp.com/secure")
    await session_mod.release_host_session(session, "u1")

    fakes.save_storage_state.assert_awaited_once_with(
        "u1", "the-internet.herokuapp.com", returned_state
    )


async def test_each_login_domain_is_saved_only_its_own_cookies_and_storage(
    monkeypatch: pytest.MonkeyPatch,
    host_client: FakeHostClient,
) -> None:
    """Regression (Greptile on #876): the whole returned state was saved under every login site, so each record held the other's cookies."""
    fakes = _make_session_fakes(monkeypatch)
    returned_state: StorageState = {
        "cookies": [
            {"name": "session", "value": "f", "domain": "flights.example.com", "path": "/"},
            {"name": "sid", "value": "n", "domain": "news.example.com", "path": "/"},
            {"name": "sso", "value": "s", "domain": ".example.com", "path": "/"},
        ],
        "origins": [
            {"origin": "https://flights.example.com", "localStorage": []},
            {"origin": "https://news.example.com", "localStorage": []},
        ],
    }
    fakes.load_storage_state.return_value = {"cookies": ["seeded"]}
    host_client.states["s1"] = returned_state

    session = await session_mod.open_host_session(
        host_url=_HOST, user_id="u1", start_url="https://news.example.com/a"
    )
    session.mark_authenticated("https://flights.example.com/account")
    await session_mod.release_host_session(session, "u1")

    written = [
        *fakes.save_storage_state.await_args_list,
        *fakes.refresh_storage_state.await_args_list,
    ]
    saved = {call.args[1]: call.args[2] for call in written}
    cookies, origins = returned_state["cookies"], returned_state["origins"]
    assert saved == {
        "flights.example.com": {"cookies": [cookies[0], cookies[2]], "origins": [origins[0]]},
        "news.example.com": {"cookies": [cookies[1], cookies[2]], "origins": [origins[1]]},
    }


async def test_release_failure_is_caught_and_logged(
    monkeypatch: pytest.MonkeyPatch, host_client: FakeHostClient, fake_log: _FakeLog
) -> None:
    """A release-time failure must not propagate out of release_host_session and is logged with the actual exception type."""
    fakes = _make_session_fakes(monkeypatch)
    host_client.delete_errors["s1"] = RuntimeError("host down")

    await _round_trip()

    fakes.save_storage_state.assert_not_awaited()
    assert len(fake_log.warning_calls) == 1
    message, kwargs = fake_log.warning_calls[0]
    assert message == "[BROWSER] Failed to release browser session"
    assert kwargs["error_type"] == "RuntimeError"
    assert kwargs["browser"] == {"session_id": "s1", "operation": "release_failed"}


async def test_save_storage_state_failure_is_also_caught(
    monkeypatch: pytest.MonkeyPatch, host_client: FakeHostClient, fake_log: _FakeLog
) -> None:
    _make_session_fakes(monkeypatch)
    monkeypatch.setattr(
        session_mod, "save_storage_state", AsyncMock(side_effect=ValueError("disk full"))
    )

    session = await session_mod.open_host_session(
        host_url=_HOST, user_id="u1", start_url="https://x"
    )
    session.mark_authenticated("https://x.com/home")
    await session_mod.release_host_session(session, "u1")

    assert len(fake_log.warning_calls) == 1
    _, kwargs = fake_log.warning_calls[0]
    assert kwargs["error_type"] == "ValueError"


@pytest.mark.unit
class TestEngineFailure:
    async def test_the_probe_asks_about_this_session_and_gives_up_quickly(
        self, host_client: FakeHostClient
    ) -> None:
        """A wedged engine is what the probe detects; an unbounded read would wedge with it."""
        assert await session_mod.engine_failure(_handle("sess-9")) is None

        assert host_client.probes == [("sess-9", _HOST, BROWSER_ENGINE_PROBE_TIMEOUT_SECONDS)]

    async def test_a_session_the_host_lost_or_holds_dead_is_gone(
        self, host_client: FakeHostClient
    ) -> None:
        host_client.live = False
        assert await session_mod.engine_failure(_handle("sess-9")) is EngineFailure.SESSION_GONE
        host_client.gone.add("sess-9")
        assert await session_mod.engine_failure(_handle("sess-9")) is EngineFailure.SESSION_GONE


async def test_a_finished_sign_in_is_saved_while_the_browser_stays_open(
    monkeypatch: pytest.MonkeyPatch,
    host_client: FakeHostClient,
) -> None:
    """Regression: a run that ended without closing its browser left the sign-in unsaved for the next chat."""
    fakes = _make_session_fakes(monkeypatch)
    signed_in = _login_on("x.com", "signed-in")
    host_client.states["s1"] = signed_in
    session = await session_mod.open_host_session(
        host_url=_HOST, user_id="u1", start_url="https://x.com/login"
    )
    session.mark_authenticated("https://x.com/home")

    await session_mod.save_open_logins(session, "u1")

    fakes.save_storage_state.assert_awaited_once_with("u1", "x.com", signed_in)
    assert host_client.deleted == []


async def test_an_open_browser_no_one_signed_in_on_is_not_read(
    monkeypatch: pytest.MonkeyPatch,
    host_client: FakeHostClient,
) -> None:
    fakes = _make_session_fakes(monkeypatch)
    session = await session_mod.open_host_session(
        host_url=_HOST, user_id="u1", start_url="https://x.com/login"
    )

    await session_mod.save_open_logins(session, "u1")

    assert host_client.reads == []
    fakes.save_storage_state.assert_not_awaited()


async def test_an_unreadable_open_browser_leaves_the_save_to_its_release(
    monkeypatch: pytest.MonkeyPatch,
    host_client: FakeHostClient,
) -> None:
    fakes = _make_session_fakes(monkeypatch)
    session = await session_mod.open_host_session(
        host_url=_HOST, user_id="u1", start_url="https://x.com/login"
    )
    session.mark_authenticated("https://x.com/home")
    host_client.gone.add("s1")

    await session_mod.save_open_logins(session, "u1")

    fakes.save_storage_state.assert_not_awaited()
