"""Cover observability and contract details for app/api/v1/endpoints/browser.py.

test_browser_endpoints.py pins happy paths and HTTP status codes. This file pins
what those tests do not assert on: exact error text, wide-event context, audit
trail, and exact arguments passed to each service seam.

Wide-event fields are read back through a real boundary, captured_wide_event,
since log.set is discarded outside a boundary.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call, patch

from cryptography.fernet import Fernet
import fakeredis.aioredis
from fastapi import HTTPException
from fastapi.routing import APIRoute
from httpx import AsyncClient
import pytest
from tests.conftest import FAKE_USER
from tests.helpers import captured_wide_event, present

from app.api.v1 import browser_sign_in
from app.api.v1.dependencies.oauth_dependencies import get_user_id
from app.api.v1.endpoints import (
    browser as browser_ep,
    browser_live_view as live_view_ep,
    conversations as conversations_ep,
)
from app.api.v1.middleware.tiered_rate_limiter import RateLimitExceededException
from app.config.settings import settings
from app.constants.browser import (
    BROWSER_HANDOFF_GONE_DETAIL,
    BROWSER_HANDOFF_NOT_OWNED_DETAIL,
    BROWSER_LIVE_VIEW_NOT_WAITING_DETAIL,
    BROWSER_LOGIN_KEPT_DETAIL,
    BROWSER_PHONE_CHECK_TRIES,
    BROWSER_REOPEN_REQUEST,
    BrowserEngine,
    HandoffDecision,
    HandoffMode,
    HandoffStatus,
    SensitiveCategory,
)
from app.constants.chat import ConversationSource
from app.db.redis import redis_cache
from app.db.repositories.conversations import conversation_repository
from app.models.conversation_send_models import MessageAccepted, SendMessageRequest
from app.models.user_models import AuthenticatedUser
from app.schemas.browser import (
    BrowserLoginResponse,
    HandoffDecisionRequest,
    SiteLoginRequest,
)
from app.services.browser import (
    handoff_buttons,
    host_client,
    live,
    phone_check,
    storage_persistence,
)
from app.services.browser.exceptions import (
    BrowserClosedLoginKept,
    BrowserHandoffNotOwned,
    SiteLoginRefused,
)
from app.services.browser.live_code import mint_live_code
from app.services.browser.paused import PausedBrowser, load_paused, save_paused
from app.services.browser.phone_check import PhoneCheckOutcome, check_phone_number
from app.services.browser.session import BrowserHostSession
from app.services.browser.store import (
    BrowserRecord,
    PendingHandoff,
    load_record,
    save_record,
    take_record,
)
from app.services.browser.takeover_token import (
    TAKEOVER_TOKEN_TTL_SECONDS,
    takeover_token_ttl_seconds,
    verify_takeover_token,
)
from app.utils.errors import ConversationNotFoundError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.browser import BrowserHandoffResolved, BrowserReopenRequested

pytestmark = pytest.mark.unit

USER_ID = "6812f0b3c9a14e2b7d5a91cc"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


class _SinkRecorder:
    """Stand in for the loguru sink so real-time lines become assertable.

    log.info and log.audit write through the module-level _loguru global;
    patching it is the only way to see the info line, which never reaches
    the wide event.
    """

    def __init__(self) -> None:
        self.lines: list[tuple[str, str, dict[str, Any]]] = []
        self._bound: dict[str, Any] = {}

    def opt(self, **_kwargs: Any) -> _SinkRecorder:
        return self

    def bind(self, **kwargs: Any) -> _SinkRecorder:
        self._bound = kwargs
        return self

    def info(self, message: str) -> None:
        self.lines.append(("INFO", message, dict(self._bound)))

    def log(self, level: str, message: str) -> None:
        self.lines.append((level, message, dict(self._bound)))

    def __getattr__(self, name: str) -> Any:
        return lambda *_a, **_k: None

    def at(self, level: str) -> list[tuple[str, dict[str, Any]]]:
        """Return the (message, bound fields) pairs emitted at level."""
        return [(msg, fields) for lvl, msg, fields in self.lines if lvl == level]


@asynccontextmanager
async def _recorded() -> AsyncGenerator[tuple[dict[str, Any], _SinkRecorder]]:
    """Return a real wide-event boundary plus a capture of the real-time log lines."""
    recorder = _SinkRecorder()
    with patch("shared.py.wide_events._loguru", recorder):
        async with captured_wide_event() as event:
            yield event, recorder


def _make_login(domain: str) -> BrowserLoginResponse:
    return BrowserLoginResponse(
        domain=domain,
        updated_at=datetime.now(UTC),
        expires_at=None,
        source=None,
        source_browser=None,
        source_ip=None,
    )


def _browser_record(session_id: str, user_id: str = USER_ID) -> BrowserRecord:
    return BrowserRecord(
        user_id=user_id,
        host=BrowserHostSession(
            session_id=session_id,
            cdp_url=f"ws://host/cdp/{session_id}",
            host_url="http://host",
            engine=BrowserEngine.CHROMIUM,
            live_ws=f"ws://host/live/{session_id}",
            start_domain="shop.test",
        ),
        task="Apply",
        source=ConversationSource.TELEGRAM,
        opened_at=0.0,
    )


_HANDOFF = "h1"


@dataclass
class _ButtonWorld:
    """What the buttons reach: the messages sent to the conversation, as whom, and the Stops pressed."""

    sent: list[tuple[str, str, str, str]] = field(default_factory=list)
    message_ids: list[str] = field(default_factory=list)
    charged: list[str] = field(default_factory=list)
    stopped: list[tuple[str, str]] = field(default_factory=list)


@pytest.fixture
async def button_world(
    fake_redis: fakeredis.aioredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> _ButtonWorld:
    """Open c1's browser (a Telegram chat) waiting on a sign-in handoff, over fakeredis."""
    world = _ButtonWorld()

    async def _send(
        conversation_id: str,
        user: AuthenticatedUser,
        body: SendMessageRequest,
        surface: ConversationSource,
    ) -> None:
        world.message_ids.append(body.message_id)
        world.sent.append((conversation_id, body.text, surface, user.user_id))

    async def _source(conversation_id: str, *, user_id: str) -> ConversationSource | None:
        return (
            ConversationSource.TELEGRAM if (conversation_id, user_id) == ("c1", USER_ID) else None
        )

    async def _stop(conversation_id: str, user_id: str) -> None:
        world.stopped.append((conversation_id, user_id))

    # A settle's write holds the host context as long as the record lives; no host runs here.
    monkeypatch.setattr(host_client, "renew_session_lease", AsyncMock())

    async def _charge(user_id: str) -> None:
        world.charged.append(user_id)

    monkeypatch.setattr(handoff_buttons, "charge_turn", _charge, raising=False)
    monkeypatch.setattr(handoff_buttons, "send_message", _send)
    monkeypatch.setattr(handoff_buttons, "press_stop", _stop)
    monkeypatch.setattr(conversation_repository, "get_source", _source)
    waiting = _browser_record("sess-1")
    waiting.handoff = PendingHandoff(
        handoff_id=_HANDOFF,
        category=SensitiveCategory.CREDENTIALS,
        mode=HandoffMode.TAKE_OVER,
        url="https://accounts.test/login",
    )
    await save_record("c1", waiting)
    return world


class TestDecideBrowserHandoff:
    async def test_done_settles_it_and_starts_the_executors_next_run_with_the_users_words(
        self, button_world: _ButtonWorld
    ) -> None:
        """A3: Done settled a Redis wait the blocked run read; now it is the user's message, which starts the next run."""
        payload = HandoffDecisionRequest(decision=HandoffDecision.CONTINUE, message="skip it")

        async with captured_wide_event() as event:
            resp = await browser_ep.decide_browser_handoff(_HANDOFF, payload, USER_ID)

        assert (resp.handoff_id, resp.status) == (_HANDOFF, HandoffStatus.COMPLETED)
        assert event["user"] == {"id": USER_ID}
        assert event["browser"] == {
            "handoff_id": _HANDOFF,
            "decision": "continue",
            "handoff_status": "completed",
        }
        waiting = await load_record("c1")
        assert waiting is not None
        assert waiting.handoff is None
        assert "accounts.test" in waiting.host.login_domains
        assert button_world.sent == [
            (
                "c1",
                "[From the browser handoff card] continue: skip it",
                ConversationSource.TELEGRAM,
                USER_ID,
            )
        ]
        assert button_world.stopped == []

    async def test_a_second_tap_finds_the_handoff_gone(self, button_world: _ButtonWorld) -> None:
        payload = HandoffDecisionRequest(decision=HandoffDecision.CONTINUE)
        await browser_ep.decide_browser_handoff(_HANDOFF, payload, USER_ID)

        with pytest.raises(HTTPException) as exc:
            await browser_ep.decide_browser_handoff(_HANDOFF, payload, USER_ID)

        assert (exc.value.status_code, exc.value.detail) == (410, BROWSER_HANDOFF_GONE_DETAIL)
        assert len(button_world.sent) == 1

    @pytest.mark.parametrize(
        ("handoff_id", "user_id", "code", "detail"),
        [
            (_HANDOFF, "intruder", 403, BROWSER_HANDOFF_NOT_OWNED_DETAIL),
            ("other", USER_ID, 410, BROWSER_HANDOFF_GONE_DETAIL),
            ("gone", USER_ID, 410, BROWSER_HANDOFF_GONE_DETAIL),
        ],
    )
    async def test_another_users_or_a_gone_handoff_is_refused(
        self,
        button_world: _ButtonWorld,
        handoff_id: str,
        user_id: str,
        code: int,
        detail: str,
    ) -> None:
        payload = HandoffDecisionRequest(decision=HandoffDecision.CANCEL)

        with pytest.raises(HTTPException) as exc:
            await browser_ep.decide_browser_handoff(handoff_id, payload, user_id)

        assert (exc.value.status_code, exc.value.detail) == (code, detail)
        assert (button_world.sent, button_world.stopped) == ([], [])
        waiting = await load_record("c1")
        assert waiting is not None and waiting.handoff is not None

    async def test_stop_task_on_the_live_page_is_a_stop_of_the_conversation(
        self, button_world: _ButtonWorld
    ) -> None:
        """A3: Stop task settled the Redis wait; now it goes through the normal Stop, which releases the browser."""
        code = await mint_live_code("sess-1", USER_ID, _HANDOFF, "c1")
        payload = HandoffDecisionRequest(decision=HandoffDecision.CANCEL)

        async with captured_wide_event() as event:
            resp = await live_view_ep.decide_live_view_handoff(code, payload)

        assert (resp.handoff_id, resp.status) == (_HANDOFF, HandoffStatus.CANCELLED)
        assert event["browser"] == {
            "operation": "live_view_decision",
            "decision": "cancel",
            "handoff_id": _HANDOFF,
            "handoff_status": "cancelled",
        }
        assert button_world.stopped == [("c1", USER_ID)]
        assert button_world.sent == []
        # Settled, the link no longer opens anything.
        with pytest.raises(HTTPException) as exc:
            await live_view_ep.decide_live_view_handoff(code, payload)
        assert (exc.value.status_code, exc.value.detail) == (
            404,
            BROWSER_LIVE_VIEW_NOT_WAITING_DETAIL,
        )

    async def test_reopen_on_a_lapsed_link_asks_gaia_in_the_users_chat_each_time(
        self, button_world: _ButtonWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: list[tuple[object, ...]] = []
        monkeypatch.setattr(handoff_buttons, "capture", lambda *args: captured.append(args))
        code = await mint_live_code("sess-1", USER_ID, _HANDOFF, "c1")
        await take_record("c1")
        await save_paused(
            "c1",
            PausedBrowser(
                user_id=USER_ID,
                task="Apply",
                source=ConversationSource.TELEGRAM,
                url="https://accounts.test/login",
                handoff_id=_HANDOFF,
            ),
        )

        async with captured_wide_event() as event:
            await live_view_ep.reopen_lapsed_live_view(code)
        await live_view_ep.reopen_lapsed_live_view(code)

        ask = ("c1", BROWSER_REOPEN_REQUEST, ConversationSource.TELEGRAM, USER_ID)
        assert button_world.sent == [ask, ask]
        # A resend of one id is dropped, so a second ask after a failed reopen needs its own.
        assert len(set(button_world.message_ids)) == 2
        assert event["browser"] == {"operation": "live_view_reopen", "handoff_id": _HANDOFF}
        assert event["user"] == {"id": USER_ID}
        assert captured == [(UserId(USER_ID), BrowserReopenRequested())] * 2
        # Asking is all it does: the run that answers reopens the browser.
        assert await load_paused("c1") is not None

    async def test_reopen_asks_too_while_the_browser_is_yet_to_be_paused(
        self, button_world: _ButtonWorld
    ) -> None:
        code = await mint_live_code("sess-1", USER_ID, _HANDOFF, "c1")

        await live_view_ep.reopen_lapsed_live_view(code)

        assert [text for _, text, _, _ in button_world.sent] == [BROWSER_REOPEN_REQUEST]

    async def test_reopen_is_a_turn_of_the_owners_and_refused_past_their_limit(
        self, button_world: _ButtonWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The link needs no sign-in, so whoever holds it could start runs without end."""
        code = await mint_live_code("sess-1", USER_ID, _HANDOFF, "c1")
        await live_view_ep.reopen_lapsed_live_view(code)
        assert button_world.charged == [USER_ID]
        spent = RateLimitExceededException("chat_messages")
        monkeypatch.setattr(handoff_buttons, "charge_turn", AsyncMock(side_effect=spent))

        with pytest.raises(RateLimitExceededException):
            await live_view_ep.reopen_lapsed_live_view(code)

        assert len(button_world.sent) == 1

    async def test_reopen_once_the_step_is_over_says_so_and_asks_nothing(
        self, button_world: _ButtonWorld
    ) -> None:
        code = await mint_live_code("sess-1", USER_ID, _HANDOFF, "c1")
        await take_record("c1")

        for target in (code, "never-minted"):
            with pytest.raises(HTTPException) as exc:
                await live_view_ep.reopen_lapsed_live_view(target)
            assert (exc.value.status_code, exc.value.detail) == (410, BROWSER_HANDOFF_GONE_DETAIL)

        assert button_world.sent == []

    async def test_reopen_starts_nothing_for_an_account_being_deleted(
        self, button_world: _ButtonWorld, account_owner: AsyncMock
    ) -> None:
        """The link needs no sign-in, so the locked account's own sign-in check never sees it."""
        code = await mint_live_code("sess-1", USER_ID, _HANDOFF, "c1")
        account_owner.return_value = SimpleNamespace(deletion=object())

        with pytest.raises(HTTPException) as exc:
            await live_view_ep.reopen_lapsed_live_view(code)

        assert exc.value.status_code == 410
        account_owner.assert_awaited_once_with(USER_ID)
        assert (button_world.sent, button_world.charged) == ([], [])

    async def test_a_decision_is_counted_once_as_the_users(
        self, button_world: _ButtonWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: list[tuple[object, ...]] = []
        monkeypatch.setattr(live, "capture", lambda *args: captured.append(args))

        await handoff_buttons.decide_handoff_by_button(
            _HANDOFF, HandoffDecision.CANCEL, USER_ID, None
        )

        assert captured == [
            (UserId(USER_ID), BrowserHandoffResolved(decision="cancel", with_note=False))
        ]

    async def test_a_sign_in_made_on_the_phone_is_counted_as_one(
        self, button_world: _ButtonWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: list[tuple[object, ...]] = []
        monkeypatch.setattr(live, "capture", lambda *args: captured.append(args))

        await handoff_buttons.decide_handoff_by_button(
            _HANDOFF, HandoffDecision.CONTINUE, USER_ID, None, signed_in_on_phone=True
        )

        assert captured == [
            (
                UserId(USER_ID),
                BrowserHandoffResolved(
                    decision="continue", with_note=False, signed_in_on_phone=True
                ),
            )
        ]

    async def test_a_decision_with_a_note_is_counted_as_carrying_one(
        self, button_world: _ButtonWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: list[tuple[object, ...]] = []
        monkeypatch.setattr(live, "capture", lambda *args: captured.append(args))

        await handoff_buttons.decide_handoff_by_button(
            _HANDOFF, HandoffDecision.CANCEL, USER_ID, "  too slow  "
        )

        assert captured == [
            (UserId(USER_ID), BrowserHandoffResolved(decision="cancel", with_note=True))
        ]

    async def test_a_done_whose_conversation_is_gone_names_that_conversation(
        self, button_world: _ButtonWorld
    ) -> None:
        orphan = _browser_record("sess-2")
        orphan.handoff = PendingHandoff(
            handoff_id="h2",
            category=SensitiveCategory.NONE,
            mode=HandoffMode.TAKE_OVER,
            url="https://shop.test/",
        )
        await save_record("c-gone", orphan)

        with pytest.raises(ConversationNotFoundError) as refused:
            await handoff_buttons.decide_handoff_by_button(
                "h2", HandoffDecision.CONTINUE, USER_ID, None
            )

        assert refused.value.meta == {"conversation_id": "c-gone"}
        assert button_world.sent == []

    async def test_a_live_page_whose_handoff_is_gone_says_so(
        self, button_world: _ButtonWorld
    ) -> None:
        code = await mint_live_code("sess-1", USER_ID, "expired", "c1")

        with pytest.raises(HTTPException) as exc:
            await live_view_ep.decide_live_view_handoff(
                code, HandoffDecisionRequest(decision=HandoffDecision.CONTINUE)
            )

        assert (exc.value.status_code, exc.value.detail) == (410, BROWSER_HANDOFF_GONE_DETAIL)


# ---------------------------------------------------------------------------
# GET /browser/sessions/{session_id}/live-view-token
# ---------------------------------------------------------------------------


@pytest.fixture
def takeover_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "BROWSER_TAKEOVER_TOKEN_SECRET", "x" * 40, raising=False)


@pytest.mark.usefixtures("takeover_secret")
class TestGetLiveViewToken:
    async def test_the_owner_gets_a_token_for_that_session_alone(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        await save_record("c1", _browser_record("sess-1", "user-1"))

        async with captured_wide_event() as event:
            resp = await browser_ep.get_live_view_token("sess-1", "user-1")

        claims = verify_takeover_token(resp.token)
        assert (claims.session_id, claims.user_id) == ("sess-1", "user-1")
        # The lifetime the card renews by is the one the token was minted with.
        assert resp.expires_in == TAKEOVER_TOKEN_TTL_SECONDS
        assert takeover_token_ttl_seconds(claims) > TAKEOVER_TOKEN_TTL_SECONDS - 5
        assert event["user"] == {"id": "user-1"}
        assert event["browser"] == {"session_id": "sess-1", "operation": "live_view_token"}

    @pytest.mark.parametrize("owner", ["someone-else", None])
    async def test_no_token_for_a_session_the_caller_does_not_own(
        self, fake_redis: fakeredis.aioredis.FakeRedis, owner: str | None
    ) -> None:
        # Owned by user-1, but not the session asked about: ownership is of the requested one.
        await save_record("c-other", _browser_record("sess-other", "user-1"))
        if owner is not None:
            await save_record("c1", _browser_record("sess-1", owner))

        with pytest.raises(HTTPException) as refused:
            await browser_ep.get_live_view_token("sess-1", "user-1")

        assert (refused.value.status_code, refused.value.detail) == (
            403,
            "Not authorized for this session",
        )


# ---------------------------------------------------------------------------
# GET /browser/logins
# ---------------------------------------------------------------------------


class TestListBrowserLoginsContract:
    async def test_wide_event_records_the_operation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(browser_ep, "list_saved_logins", AsyncMock(return_value=[]))
        async with _recorded() as (event, _recorder):
            await browser_ep.list_browser_logins_endpoint(USER_ID)
            assert event["user"] == {"id": USER_ID}
            assert event["browser"] == {"operation": "list_logins"}

    async def test_listing_leaves_an_audit_entry_with_the_count(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        logins = [_make_login("example.com"), _make_login("google.com")]
        monkeypatch.setattr(browser_ep, "list_saved_logins", AsyncMock(return_value=logins))
        async with _recorded() as (event, recorder):
            await browser_ep.list_browser_logins_endpoint(USER_ID)
            assert event["audit"] == [
                {
                    "msg": "browser logins listed",
                    "actor": USER_ID,
                    "resource": "browser/logins",
                    "count": 2,
                }
            ]
            assert recorder.at("AUDIT")[0][0] == "browser logins listed"

    async def test_audit_count_tracks_an_empty_result(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(browser_ep, "list_saved_logins", AsyncMock(return_value=[]))
        async with _recorded() as (event, _recorder):
            await browser_ep.list_browser_logins_endpoint(USER_ID)
            assert event["audit"][0]["count"] == 0

    async def test_returns_the_domains_the_service_reported(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        logins = [_make_login("example.com"), _make_login("google.com")]
        monkeypatch.setattr(browser_ep, "list_saved_logins", AsyncMock(return_value=logins))
        result = await browser_ep.list_browser_logins_endpoint(USER_ID)
        assert [login.domain for login in result] == ["example.com", "google.com"]


# ---------------------------------------------------------------------------
# DELETE /browser/logins/{domain}
# ---------------------------------------------------------------------------


class TestForgetBrowserLoginContract:
    async def test_wide_event_records_operation_and_domain(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(browser_ep, "forget_saved_login", AsyncMock())
        async with _recorded() as (event, _recorder):
            await browser_ep.forget_browser_login_endpoint("example.com", USER_ID)
            assert event["user"] == {"id": USER_ID}
            assert event["browser"] == {"operation": "forget_login", "domain": "example.com"}

    async def test_audit_entry_names_the_domain_as_the_resource(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(browser_ep, "forget_saved_login", AsyncMock())
        async with _recorded() as (event, recorder):
            await browser_ep.forget_browser_login_endpoint("github.com", USER_ID)
            assert event["audit"] == [
                {"msg": "browser login forgotten", "actor": USER_ID, "resource": "github.com"}
            ]
            assert recorder.at("AUDIT")[0][0] == "browser login forgotten"

    async def test_failed_deletion_is_not_audited_as_done(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            browser_ep, "forget_saved_login", AsyncMock(side_effect=RuntimeError("database down"))
        )
        async with _recorded() as (event, _recorder):
            with pytest.raises(RuntimeError, match="database down"):
                await browser_ep.forget_browser_login_endpoint("github.com", USER_ID)
            assert "audit" not in event


# ---------------------------------------------------------------------------
# DELETE /browser/logins
# ---------------------------------------------------------------------------


class TestClearBrowserLoginsContract:
    async def test_wide_event_records_the_operation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(browser_ep, "forget_saved_login", AsyncMock())
        async with _recorded() as (event, _recorder):
            await browser_ep.clear_browser_logins_endpoint(USER_ID)
            assert event["user"] == {"id": USER_ID}
            assert event["browser"] == {"operation": "clear_logins"}

    async def test_clearing_leaves_a_scope_limited_audit_entry(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(browser_ep, "forget_saved_login", AsyncMock())
        async with _recorded() as (event, recorder):
            await browser_ep.clear_browser_logins_endpoint("user-abc")
            assert event["audit"] == [
                {"msg": "browser logins cleared", "actor": "user-abc", "resource": "browser/logins"}
            ]
            assert recorder.at("AUDIT")[0][0] == "browser logins cleared"

    async def test_failed_clear_is_not_audited_as_done(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            browser_ep, "forget_saved_login", AsyncMock(side_effect=RuntimeError("database down"))
        )
        async with _recorded() as (event, _recorder):
            with pytest.raises(RuntimeError, match="database down"):
                await browser_ep.clear_browser_logins_endpoint(USER_ID)
            assert "audit" not in event


# ---------------------------------------------------------------------------
# Route metadata — the decorators are part of the contract the web app sees
# ---------------------------------------------------------------------------


class TestRouteMetadata:
    def _route(self, path: str, method: str) -> APIRoute:
        for route in browser_ep.router.routes:
            if (
                isinstance(route, APIRoute)
                and route.path == path
                and method in present(route.methods)
            ):
                return route
        raise AssertionError(f"no {method} route for {path}")

    @pytest.mark.parametrize(
        ("path", "method"),
        [
            ("/browser/logins/{domain}", "DELETE"),
            ("/browser/logins", "DELETE"),
        ],
    )
    def test_deletions_answer_204(self, path: str, method: str) -> None:
        assert self._route(path, method).status_code == 204

    def test_reads_and_writes_use_the_expected_methods(self) -> None:
        assert self._route("/browser/handoffs/{handoff_id}/decision", "POST") is not None
        assert self._route("/browser/sessions/{session_id}/live-view-token", "GET") is not None
        assert self._route("/browser/logins", "GET") is not None


# ---------------------------------------------------------------------------
# The authenticated user through the real dependency (not a hand-made dict)
# ---------------------------------------------------------------------------


class TestAuthenticatedUserThroughTheApp:
    """get_current_user yields an AuthenticatedUser, never a dict.

    These go through the mounted app so the real dependency result reaches the
    handler; a handler that treats it as a mapping 500s here and nowhere else.
    """

    async def test_decision_with_a_note_returns_200_and_forwards_the_note(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        resolve = AsyncMock(return_value=HandoffStatus.COMPLETED)
        monkeypatch.setattr(browser_ep, "decide_handoff_by_button", resolve)

        resp = await client.post(
            "/api/v1/browser/handoffs/h-1/decision",
            json={"decision": "continue", "message": "skip the login"},
        )

        assert resp.status_code == 200
        assert resp.json() == {"handoff_id": "h-1", "status": "completed"}
        assert resolve.await_args == call(
            "h-1", HandoffDecision.CONTINUE, FAKE_USER.user_id, "skip the login"
        )

    @pytest.mark.parametrize(
        ("path", "method"),
        [
            ("/browser/handoffs/{handoff_id}/decision", "POST"),
            ("/browser/sessions/{session_id}/live-view-token", "GET"),
            ("/browser/import/token", "POST"),
        ],
    )
    def test_user_id_comes_from_the_auth_dependency(self, path: str, method: str) -> None:
        """A route resolving its own id from request.state is how the 500s got in."""
        route = next(
            r
            for r in browser_ep.router.routes
            if isinstance(r, APIRoute) and r.path == path and method in present(r.methods)
        )
        assert [d.call for d in route.dependant.dependencies] == [get_user_id]


class TestFinishHandoffSignIn:
    """A sign-in made in the phone app: every answer the phone shows its user."""

    _PAYLOAD = SiteLoginRequest.model_validate(
        {
            "url": "https://shop.com/account",
            "cookies": [{"name": "sid", "value": "v", "domain": ".shop.com", "httpOnly": True}],
        }
    )

    async def test_a_sign_in_carries_on_and_leaves_an_audit_entry(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        finish = AsyncMock(return_value=HandoffStatus.COMPLETED)
        monkeypatch.setattr(browser_sign_in, "finish_sign_in", finish)

        async with captured_wide_event() as event:
            resp = await browser_ep.finish_handoff_sign_in(_HANDOFF, self._PAYLOAD, USER_ID)

        assert event["user"] == {"id": USER_ID}
        assert event["browser"] == {
            "handoff_id": _HANDOFF,
            "operation": "phone_sign_in",
            "handoff_status": "completed",
        }
        assert event["audit"] == [
            {
                "msg": "signed GAIA's browser in from the phone",
                "actor": USER_ID,
                "handoff_id": _HANDOFF,
            }
        ]
        assert (resp.handoff_id, resp.status) == (_HANDOFF, HandoffStatus.COMPLETED)
        finish.assert_awaited_once_with(_HANDOFF, USER_ID, self._PAYLOAD)

    @pytest.mark.parametrize(
        ("raised", "code", "detail"),
        [
            (BrowserHandoffNotOwned("no"), 403, BROWSER_HANDOFF_NOT_OWNED_DETAIL),
            (BrowserClosedLoginKept("c1"), 410, BROWSER_LOGIN_KEPT_DETAIL),
            (SiteLoginRefused("Not this site"), 422, "Not this site"),
            (None, 410, BROWSER_HANDOFF_GONE_DETAIL),
        ],
        ids=["another-users", "browser-closed", "refused", "gone"],
    )
    async def test_a_sign_in_gaia_cannot_use_says_why(
        self,
        monkeypatch: pytest.MonkeyPatch,
        raised: Exception | None,
        code: int,
        detail: str,
    ) -> None:
        monkeypatch.setattr(
            browser_sign_in, "finish_sign_in", AsyncMock(side_effect=raised, return_value=None)
        )

        with pytest.raises(HTTPException) as exc:
            await browser_ep.finish_handoff_sign_in(_HANDOFF, self._PAYLOAD, USER_ID)

        assert (exc.value.status_code, exc.value.detail) == (code, detail)


_PHONE = "a secret this phone made for itself"


class TestLinkSignIn:
    """A sign-in made from a texted link: the code says whose browser it is, never whose phone."""

    @pytest.fixture(autouse=True)
    def _sealed_with_a_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            settings, "BROWSER_STATE_ENCRYPTION_KEY", Fernet.generate_key().decode()
        )
        monkeypatch.setattr(storage_persistence, "_cipher", None)

    async def test_the_number_sent_from_gaias_own_chat_is_used_as_from_a_chat_app(
        self, button_world: _ButtonWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """GAIA took the number for a one-time code and asked for the sign-in again."""
        finish = AsyncMock(return_value=HandoffStatus.COMPLETED)
        monkeypatch.setattr(phone_check, "finish_sign_in", finish)
        submit = AsyncMock(
            return_value=MessageAccepted(conversation_id="c1", message_id="m1", seq=1)
        )
        monkeypatch.setattr(conversations_ep, "submit_message", submit)
        made = SiteLoginRequest(url="https://accounts.test/login", cookies=[])
        number = await phone_check.hold_login(_HANDOFF, USER_ID, _PHONE, made)
        said = f"My phone shows {number[:3]} {number[3:]}"

        await conversations_ep.send_message_endpoint(
            MagicMock(headers={}),
            "c1",
            SendMessageRequest(message_id="m1", text=said),
            AuthenticatedUser(user_id=USER_ID),
        )

        finish.assert_awaited_once_with(_HANDOFF, USER_ID, made)
        assert submit.await_args is not None
        assert submit.await_args.args[2].text == f"{said}\n{PhoneCheckOutcome.SIGNED_IN.value}"

    async def test_a_login_waits_until_the_links_owner_sends_the_number_the_phone_shows(
        self, button_world: _ButtonWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        finish = AsyncMock(return_value=HandoffStatus.COMPLETED)
        monkeypatch.setattr(browser_sign_in, "finish_sign_in", finish)
        monkeypatch.setattr(phone_check, "finish_sign_in", finish)
        code = await mint_live_code("sess-1", USER_ID, _HANDOFF, "c1")
        page = await live_view_ep.read_link_sign_in(code)
        assert (page.handoff_id, page.url) == (_HANDOFF, "https://accounts.test/login")
        made = SiteLoginRequest(url=page.url, cookies=[])

        shown = await live_view_ep.finish_link_sign_in(code, made, _PHONE)

        assert shown.status is None
        assert shown.confirm_number is not None
        finish.assert_not_awaited()

        said = f"My phone shows {shown.confirm_number[:3]} {shown.confirm_number[3:]}"
        assert await check_phone_number(USER_ID, said) is PhoneCheckOutcome.SIGNED_IN
        finish.assert_awaited_once_with(_HANDOFF, USER_ID, made)

        # The phone is known from then on, and only that phone.
        again = await live_view_ep.finish_link_sign_in(code, made, _PHONE)
        assert (again.status, again.confirm_number) == (HandoffStatus.COMPLETED, None)
        other = await live_view_ep.finish_link_sign_in(code, made, "another phone " * 4)
        assert other.confirm_number is not None

    @pytest.mark.regression
    async def test_a_login_made_from_somebody_elses_link_is_thrown_away(
        self, button_world: _ButtonWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Whoever texted their own link to someone got that person's login."""
        finish = AsyncMock(return_value=HandoffStatus.COMPLETED)
        monkeypatch.setattr(phone_check, "finish_sign_in", finish)
        code = await mint_live_code("sess-1", USER_ID, _HANDOFF, "c1")
        made = SiteLoginRequest(url="https://accounts.test/login", cookies=[])
        # Known to its own user, which says nothing of anyone else's link.
        await redis_cache.client.set(
            phone_check._known_key("victim", phone_check._phone_key(_PHONE)), "1"
        )
        number = (await live_view_ep.finish_link_sign_in(code, made, _PHONE)).confirm_number
        assert number is not None

        assert await check_phone_number("victim", number) is PhoneCheckOutcome.NOT_THEIRS

        # Nor can the link's owner have it afterwards.
        assert await check_phone_number(USER_ID, number) is None
        finish.assert_not_awaited()

    async def test_a_waiting_login_is_kept_sealed_and_cannot_be_guessed_at(
        self,
        button_world: _ButtonWorld,
        fake_redis: fakeredis.aioredis.FakeRedis,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(phone_check, "finish_sign_in", AsyncMock())
        code = await mint_live_code("sess-1", USER_ID, _HANDOFF, "c1")
        made = SiteLoginRequest(url="https://accounts.test/login?very=secret", cookies=[])
        number = (await live_view_ep.finish_link_sign_in(code, made, _PHONE)).confirm_number
        held = await fake_redis.get(f"browser:phonecheck:{number}")
        assert held is not None
        assert "very=secret" not in str(held) and _PHONE not in str(held)

        wrong = "000000" if number != "000000" else "000001"
        for _ in range(BROWSER_PHONE_CHECK_TRIES):
            assert await check_phone_number(USER_ID, wrong) is None
        assert await check_phone_number(USER_ID, str(number)) is None

    async def test_a_message_that_only_happens_to_hold_digits_is_left_alone(
        self, button_world: _ButtonWorld
    ) -> None:
        for text in ("call me on 9876543210", "invoice 123456 is due, please pay it today"):
            assert await check_phone_number(USER_ID, text) is None

    async def test_a_link_that_opens_nothing_names_no_page_and_takes_no_login(
        self, button_world: _ButtonWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        finish = AsyncMock()
        monkeypatch.setattr(browser_sign_in, "finish_sign_in", finish)
        made = SiteLoginRequest(url="https://accounts.test/login", cookies=[])

        for answer in (
            live_view_ep.read_link_sign_in("unknown"),
            live_view_ep.finish_link_sign_in("unknown", made, _PHONE),
        ):
            with pytest.raises(HTTPException) as exc:
                await answer
            assert exc.value.status_code == 404
        finish.assert_not_awaited()
