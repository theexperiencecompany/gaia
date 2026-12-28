"""Tests for BotAuthMiddleware — bot platform authentication.

Covers: JWT bearer auth (valid, invalid, missing fields), API key + platform
headers auth (cached, uncached, missing user), the routes covered, already-
authenticated requests, and edge cases around missing settings.
"""

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI, Request, Response
from httpx import ASGITransport, AsyncClient
from jwt import InvalidTokenError
import pytest
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.constants.cache import TEN_MINUTES_TTL
from app.constants.log_tags import LogTag
from app.core.bot_auth_middleware import BotAuthMiddleware
from app.models.user_models import AuthenticatedUser, UserDocument
from app.services.bot_token_service import BotSessionClaims
from app.services.turn_timings import TurnPhase, TurnStep, begin_turn_timings
from app.utils.log_identifiers import hash_platform_user_id
from tests.helpers import last_await

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

FAKE_USER_DATA = UserDocument(
    id="5a2e084061eae2209d14bb47",
    email="bot@example.com",
    name="Bot User",
    picture="https://example.com/pic.png",
)

FAKE_JWT_PAYLOAD = BotSessionClaims(
    user_id="5a2e084061eae2209d14bb47",
    platform="discord",
    platform_user_id="disc_999",
)


#: One of the routes the bots call.
BOT_PATH = "/api/v1/bot/test"


def _build_app(path: str = BOT_PATH) -> FastAPI:
    """Create a minimal FastAPI app with BotAuthMiddleware installed."""
    app = FastAPI()
    app.add_middleware(BotAuthMiddleware)

    @app.get(path)
    async def api_test(request: Request) -> dict[str, Any]:
        return {
            "authenticated": getattr(request.state, "authenticated", False),
            "user": getattr(request.state, "user", None),
            "bot_api_key_valid": getattr(request.state, "bot_api_key_valid", False),
            "bot_platform": getattr(request.state, "bot_platform", None),
            "bot_platform_user_id": getattr(request.state, "bot_platform_user_id", None),
        }

    return app


# ---------------------------------------------------------------------------
# Routes the bot credentials authenticate
# ---------------------------------------------------------------------------

BOT_ROUTES = (
    "/api/v1/bot/messages",
    "/api/v1/bot/settings/telegram/42",
    "/api/v1/workflows",
    "/api/v1/workflows/wf1",
    "/api/v1/workflows/wf1/execute",
    "/api/v1/todos",
    "/api/v1/todos/t1",
    "/api/v1/conversations",
    "/api/v1/conversations/c1/events",
    "/api/v1/upload",
    "/api/v1/sessions/c1/artifacts/reports/q3.pdf",
)
OTHER_ROUTES = (
    "/api/v1/user/me",
    "/api/v1/memory",
    "/api/v1/integrations/config",
    "/api/v1/payments/subscription-status",
    "/api/v1/bot",
    "/api/v1/bots/messages",
    "/api/v1/workflows/wf1/executions",
    "/api/v1/todos/t1/subtasks",
    "/api/v1/conversations/c1",
    "/api/v1/conversations/c1/messages",
    "/api/v1/upload/anything",
    "/api/v1/sessions/c1/artifacts",
    "/other/api/v1/bot/messages",
)


@pytest.mark.parametrize(
    "credential",
    [
        {
            "X-Bot-API-Key": "correct-key",
            "X-Bot-Platform": "discord",
            "X-Bot-Platform-User-Id": "disc_999",
        },
        {"Authorization": "Bearer valid.jwt.token"},
    ],
    ids=["api_key", "session_token"],
)
@pytest.mark.parametrize(
    ("path", "admitted"),
    [
        *(pytest.param(path, True) for path in BOT_ROUTES),
        *(pytest.param(path, False, marks=pytest.mark.regression) for path in OTHER_ROUTES),
    ],
)
@patch("app.core.bot_auth_middleware.get_cache", new_callable=AsyncMock)
@patch("app.core.bot_auth_middleware.verify_bot_session_token", return_value=FAKE_JWT_PAYLOAD)
@patch("app.core.bot_auth_middleware.settings")
async def test_bot_credentials_authenticate_only_on_the_routes_the_bots_call(
    mock_settings: MagicMock,
    mock_verify: MagicMock,
    mock_get_cache: AsyncMock,
    path: str,
    admitted: bool,
    credential: dict[str, str],
) -> None:
    """Regression: the bot key signed in as any linked user on every route of the API."""
    mock_settings.GAIA_BOT_API_KEY = "correct-key"
    mock_get_cache.return_value = AuthenticatedUser(user_id=FAKE_USER_DATA.id)

    async with AsyncClient(
        transport=ASGITransport(app=_build_app(path)), base_url="https://test"
    ) as client:
        body: dict[str, Any] = (await client.get(path, headers=credential)).json()

    assert body["authenticated"] is admitted
    assert (body["user"] is not None) is admitted
    # The rate limiter exempts a request this marks valid, so it stays unset elsewhere.
    assert body["bot_api_key_valid"] is (admitted and "X-Bot-API-Key" in credential)


# ---------------------------------------------------------------------------
# Already authenticated (WorkOS middleware sets request.state.authenticated)
# ---------------------------------------------------------------------------


class TestAlreadyAuthenticated:
    async def test_skips_when_already_authenticated(self) -> None:
        """If another middleware already set authenticated=True, BotAuth is a no-op."""
        app = FastAPI()

        # A middleware that sets authenticated before BotAuthMiddleware runs
        class PreAuthMiddleware(BaseHTTPMiddleware):
            async def dispatch(
                self, request: Request, call_next: RequestResponseEndpoint
            ) -> Response:
                request.state.authenticated = True
                request.state.user = AuthenticatedUser(user_id="pre_auth_user")
                return await call_next(request)

        # Order matters: last added runs first (outermost)
        app.add_middleware(BotAuthMiddleware)
        app.add_middleware(PreAuthMiddleware)

        @app.get(BOT_PATH)
        async def endpoint(request: Request) -> dict[str, Any]:
            return {
                "authenticated": request.state.authenticated,
                "user_id": request.state.user.user_id,
            }

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(BOT_PATH)

        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is True
        assert data["user_id"] == "pre_auth_user"

    @patch("app.core.bot_auth_middleware.get_cache", new_callable=AsyncMock)
    @patch("app.core.bot_auth_middleware.set_cache", new_callable=AsyncMock)
    @patch(
        "app.utils.auth_utils.user_repository.get_by_platform_id",
        new_callable=AsyncMock,
    )
    @patch("app.core.bot_auth_middleware.verify_bot_session_token")
    async def test_already_authenticated_request_is_never_re_resolved(
        self,
        mock_verify: MagicMock,
        mock_platform: AsyncMock,
        mock_set_cache: AsyncMock,
        mock_get_cache: AsyncMock,
    ) -> None:
        """A valid Authorization header for a different user must not be re-verified once request.state.authenticated is already true, or it clobbers the pre-authenticated identity."""
        mock_verify.return_value = FAKE_JWT_PAYLOAD  # resolves to "5a2e084061eae2209d14bb47"
        mock_get_cache.return_value = None
        mock_platform.return_value = FAKE_USER_DATA

        app = FastAPI()

        class PreAuthMiddleware(BaseHTTPMiddleware):
            async def dispatch(
                self, request: Request, call_next: RequestResponseEndpoint
            ) -> Response:
                request.state.authenticated = True
                request.state.user = AuthenticatedUser(user_id="pre_auth_user")
                return await call_next(request)

        app.add_middleware(BotAuthMiddleware)
        app.add_middleware(PreAuthMiddleware)

        @app.get(BOT_PATH)
        async def endpoint(request: Request) -> dict[str, Any]:
            return {
                "authenticated": request.state.authenticated,
                "user_id": request.state.user.user_id,
            }

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={"Authorization": "Bearer someone-elses-valid-jwt"},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["user_id"] == "pre_auth_user"
        mock_verify.assert_not_called()


# ---------------------------------------------------------------------------
# JWT Bearer token authentication
# ---------------------------------------------------------------------------


class TestJWTAuth:
    @pytest.fixture
    def app(self) -> FastAPI:
        return _build_app()

    @patch("app.core.bot_auth_middleware.get_cache", new_callable=AsyncMock)
    @patch("app.core.bot_auth_middleware.set_cache", new_callable=AsyncMock)
    @patch(
        "app.utils.auth_utils.user_repository.get_by_platform_id",
        new_callable=AsyncMock,
    )
    @patch("app.core.bot_auth_middleware.verify_bot_session_token")
    async def test_exactly_the_bearer_prefix_is_stripped_from_the_token(
        self,
        mock_verify: MagicMock,
        mock_platform: AsyncMock,
        mock_set_cache: AsyncMock,
        mock_get_cache: AsyncMock,
        app: FastAPI,
    ) -> None:
        """The Bearer prefix is 7 characters — the verifier must receive the token with none of its own characters eaten."""
        mock_verify.return_value = FAKE_JWT_PAYLOAD
        mock_get_cache.return_value = None
        mock_platform.return_value = FAKE_USER_DATA

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={"Authorization": "Bearer abcdef123456"},
            )

        assert resp.status_code == 200
        mock_verify.assert_called_once_with("abcdef123456")

    @patch("app.core.bot_auth_middleware.get_cache", new_callable=AsyncMock)
    @patch("app.core.bot_auth_middleware.set_cache", new_callable=AsyncMock)
    @patch(
        "app.utils.auth_utils.user_repository.get_by_platform_id",
        new_callable=AsyncMock,
    )
    @patch("app.core.bot_auth_middleware.verify_bot_session_token")
    async def test_valid_jwt_authenticates_user(
        self,
        mock_verify: MagicMock,
        mock_platform: AsyncMock,
        mock_set_cache: AsyncMock,
        mock_get_cache: AsyncMock,
        app: FastAPI,
    ) -> None:
        mock_verify.return_value = FAKE_JWT_PAYLOAD
        mock_get_cache.return_value = None  # No cached user
        mock_platform.return_value = FAKE_USER_DATA

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={"Authorization": "Bearer valid-jwt-token"},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is True
        assert data["user"]["user_id"] == "5a2e084061eae2209d14bb47"
        assert data["user"]["auth_provider"] == "bot:discord"
        assert data["user"]["bot_authenticated"] is True
        # The token's platform identity drives the lookup and the cache entry.
        mock_platform.assert_awaited_once_with("discord", "disc_999")
        mock_get_cache.assert_awaited_once_with(
            "bot_user:discord:disc_999", model=AuthenticatedUser
        )
        mock_set_cache.assert_awaited_once()
        assert last_await(mock_set_cache).args[0] == "bot_user:discord:disc_999"
        assert last_await(mock_set_cache).args[1].user_id == "5a2e084061eae2209d14bb47"
        assert last_await(mock_set_cache).kwargs == {
            "ttl": TEN_MINUTES_TTL,
            "model": AuthenticatedUser,
        }

    @patch("app.core.bot_auth_middleware.get_cache", new_callable=AsyncMock)
    @patch("app.core.bot_auth_middleware.set_cache", new_callable=AsyncMock)
    @patch("app.core.bot_auth_middleware.verify_bot_session_token")
    async def test_valid_jwt_uses_cached_user(
        self,
        mock_verify: MagicMock,
        mock_set_cache: AsyncMock,
        mock_get_cache: AsyncMock,
        app: FastAPI,
    ) -> None:
        cached_user = AuthenticatedUser(
            user_id="5a2e084061eae2209d14bb47",
            email="bot@example.com",
            name="Bot User",
            picture=None,
            auth_provider="bot:discord",
            bot_authenticated=True,
        )
        mock_verify.return_value = FAKE_JWT_PAYLOAD
        mock_get_cache.return_value = cached_user

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={"Authorization": "Bearer cached-jwt"},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is True
        assert data["user"]["user_id"] == "5a2e084061eae2209d14bb47"
        # set_cache should not be called when cache hit
        mock_set_cache.assert_not_awaited()

    @patch("app.core.bot_auth_middleware.verify_bot_session_token")
    async def test_jwt_error_falls_through(
        self,
        mock_verify: MagicMock,
        app: FastAPI,
    ) -> None:
        """An invalid token is caught; request proceeds unauthenticated."""
        mock_verify.side_effect = InvalidTokenError("expired")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={"Authorization": "Bearer bad-jwt"},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is False

    @pytest.mark.parametrize("missing", ["user_id", "platform", "platform_user_id"])
    @patch("app.core.bot_auth_middleware.get_cache", new_callable=AsyncMock)
    @patch("app.core.bot_auth_middleware.verify_bot_session_token")
    async def test_a_jwt_missing_any_claim_never_authenticates(
        self,
        mock_verify: MagicMock,
        mock_get_cache: AsyncMock,
        app: FastAPI,
        missing: str,
    ) -> None:
        claims = {"user_id": "u1", "platform": "discord", "platform_user_id": "disc_999"}
        mock_verify.return_value = BotSessionClaims(**{**claims, missing: None})
        mock_get_cache.return_value = AuthenticatedUser(user_id="u1")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={"Authorization": "Bearer incomplete-jwt"},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is False

    @patch("app.core.bot_auth_middleware.get_cache", new_callable=AsyncMock)
    @patch("app.core.bot_auth_middleware.set_cache", new_callable=AsyncMock)
    @patch(
        "app.utils.auth_utils.user_repository.get_by_platform_id",
        new_callable=AsyncMock,
    )
    @patch("app.core.bot_auth_middleware.verify_bot_session_token")
    async def test_jwt_user_id_mismatch_returns_none(
        self,
        mock_verify: MagicMock,
        mock_platform: AsyncMock,
        mock_set_cache: AsyncMock,
        mock_get_cache: AsyncMock,
        app: FastAPI,
    ) -> None:
        """If JWT user_id doesn't match the linked user's id, authentication fails."""
        mock_verify.return_value = BotSessionClaims(
            user_id="different_user_id",
            platform="discord",
            platform_user_id="disc_999",
        )
        mock_get_cache.return_value = None
        mock_platform.return_value = FAKE_USER_DATA  # id = "5a2e084061eae2209d14bb47"

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={"Authorization": "Bearer mismatch-jwt"},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is False

    @patch("app.core.bot_auth_middleware.get_cache", new_callable=AsyncMock)
    @patch(
        "app.utils.auth_utils.user_repository.get_by_platform_id",
        new_callable=AsyncMock,
    )
    @patch("app.core.bot_auth_middleware.verify_bot_session_token")
    async def test_jwt_platform_user_not_found(
        self,
        mock_verify: MagicMock,
        mock_platform: AsyncMock,
        mock_get_cache: AsyncMock,
        app: FastAPI,
    ) -> None:
        mock_verify.return_value = FAKE_JWT_PAYLOAD
        mock_get_cache.return_value = None
        mock_platform.return_value = None  # User not linked

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={"Authorization": "Bearer unlinked-jwt"},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is False


# ---------------------------------------------------------------------------
# API Key + platform headers authentication
# ---------------------------------------------------------------------------


class TestAPIKeyAuth:
    @pytest.fixture
    def app(self) -> FastAPI:
        return _build_app()

    @patch("app.core.bot_auth_middleware.get_cache", new_callable=AsyncMock)
    @patch("app.core.bot_auth_middleware.set_cache", new_callable=AsyncMock)
    @patch(
        "app.utils.auth_utils.user_repository.get_by_platform_id",
        new_callable=AsyncMock,
    )
    @patch("app.core.bot_auth_middleware.settings")
    async def test_valid_api_key_with_platform_headers(
        self,
        mock_settings: MagicMock,
        mock_platform: AsyncMock,
        mock_set_cache: AsyncMock,
        mock_get_cache: AsyncMock,
        app: FastAPI,
    ) -> None:
        mock_settings.GAIA_BOT_API_KEY = "secret-bot-key"  # pragma: allowlist secret
        mock_get_cache.return_value = None
        mock_platform.return_value = FAKE_USER_DATA

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={
                    "X-Bot-API-Key": "secret-bot-key",
                    "X-Bot-Platform": "telegram",
                    "X-Bot-Platform-User-Id": "tg_123",
                },
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is True
        assert data["user"]["auth_provider"] == "bot:telegram"
        assert data["bot_api_key_valid"] is True
        assert data["bot_platform"] == "telegram"
        assert data["bot_platform_user_id"] == "tg_123"
        mock_get_cache.assert_awaited_once_with("bot_user:telegram:tg_123", model=AuthenticatedUser)
        mock_set_cache.assert_awaited_once()
        assert last_await(mock_set_cache).args[0] == "bot_user:telegram:tg_123"
        assert last_await(mock_set_cache).args[1].user_id == "5a2e084061eae2209d14bb47"
        assert last_await(mock_set_cache).kwargs == {
            "ttl": TEN_MINUTES_TTL,
            "model": AuthenticatedUser,
        }

    @patch("app.core.bot_auth_middleware.get_cache", new_callable=AsyncMock)
    @patch("app.core.bot_auth_middleware.set_cache", new_callable=AsyncMock)
    @patch(
        "app.utils.auth_utils.user_repository.get_by_platform_id",
        new_callable=AsyncMock,
    )
    @patch("app.core.bot_auth_middleware.settings")
    async def test_the_request_resolves_the_platform_user_it_names(
        self,
        mock_settings: MagicMock,
        mock_platform: AsyncMock,
        mock_set_cache: AsyncMock,
        mock_get_cache: AsyncMock,
        app: FastAPI,
    ) -> None:
        """Two linked users on one platform must not resolve to each other; every other test hands the lookup a single canned user, so the id was never checked here before."""
        mock_settings.GAIA_BOT_API_KEY = "secret-bot-key"  # pragma: allowlist secret
        mock_get_cache.return_value = None
        linked = {
            "tg_123": FAKE_USER_DATA.model_copy(
                update={"id": "user_one", "email": "one@example.com"}
            ),
            "tg_456": FAKE_USER_DATA.model_copy(
                update={"id": "user_two", "email": "two@example.com"}
            ),
        }
        mock_platform.side_effect = lambda _platform, platform_user_id: linked.get(platform_user_id)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={
                    "X-Bot-API-Key": "secret-bot-key",
                    "X-Bot-Platform": "telegram",
                    "X-Bot-Platform-User-Id": "tg_456",
                },
            )

        assert resp.json()["user"]["user_id"] == "user_two"

    @patch("app.core.bot_auth_middleware.get_cache", new_callable=AsyncMock)
    @patch("app.core.bot_auth_middleware.settings")
    async def test_valid_api_key_with_cached_platform_user(
        self,
        mock_settings: MagicMock,
        mock_get_cache: AsyncMock,
        app: FastAPI,
    ) -> None:
        mock_settings.GAIA_BOT_API_KEY = "secret-bot-key"  # pragma: allowlist secret
        cached_user = AuthenticatedUser(
            user_id="5a2e084061eae2209d14bb47",
            email="bot@example.com",
            name="Bot User",
            picture=None,
            auth_provider="bot:slack",
            bot_authenticated=True,
        )
        mock_get_cache.return_value = cached_user

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={
                    "X-Bot-API-Key": "secret-bot-key",
                    "X-Bot-Platform": "slack",
                    "X-Bot-Platform-User-Id": "slack_456",
                },
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is True

    @patch("app.core.bot_auth_middleware.settings")
    async def test_invalid_api_key_rejected(
        self,
        mock_settings: MagicMock,
        app: FastAPI,
    ) -> None:
        mock_settings.GAIA_BOT_API_KEY = "correct-key"  # pragma: allowlist secret

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={
                    "X-Bot-API-Key": "wrong-key",
                    "X-Bot-Platform": "discord",
                    "X-Bot-Platform-User-Id": "disc_1",
                },
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is False
        assert data["bot_api_key_valid"] is False

    @patch("app.core.bot_auth_middleware.settings")
    async def test_api_key_not_configured(
        self,
        mock_settings: MagicMock,
        app: FastAPI,
    ) -> None:
        """When GAIA_BOT_API_KEY is not set, all API key auth should fail."""
        mock_settings.GAIA_BOT_API_KEY = None

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={
                    "X-Bot-API-Key": "any-key",
                    "X-Bot-Platform": "discord",
                    "X-Bot-Platform-User-Id": "disc_1",
                },
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is False

    @patch("app.core.bot_auth_middleware.get_cache", new_callable=AsyncMock)
    @patch(
        "app.utils.auth_utils.user_repository.get_by_platform_id",
        new_callable=AsyncMock,
    )
    @patch("app.core.bot_auth_middleware.settings")
    async def test_valid_api_key_without_platform_headers(
        self,
        mock_settings: MagicMock,
        mock_platform: AsyncMock,
        mock_get_cache: AsyncMock,
        app: FastAPI,
    ) -> None:
        """Valid API key but no platform/user_id headers: bot_api_key_valid=True but not authenticated."""
        mock_settings.GAIA_BOT_API_KEY = "secret-bot-key"  # pragma: allowlist secret

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={"X-Bot-API-Key": "secret-bot-key"},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is False
        assert data["bot_api_key_valid"] is True
        mock_platform.assert_not_awaited()

    @patch("app.core.bot_auth_middleware.get_cache", new_callable=AsyncMock)
    @patch(
        "app.utils.auth_utils.user_repository.get_by_platform_id",
        new_callable=AsyncMock,
    )
    @patch("app.core.bot_auth_middleware.settings")
    async def test_valid_api_key_unlinked_platform_user(
        self,
        mock_settings: MagicMock,
        mock_platform: AsyncMock,
        mock_get_cache: AsyncMock,
        app: FastAPI,
    ) -> None:
        """Valid API key + platform headers, but user not linked in DB."""
        mock_settings.GAIA_BOT_API_KEY = "secret-bot-key"  # pragma: allowlist secret
        mock_get_cache.return_value = None
        mock_platform.return_value = None

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={
                    "X-Bot-API-Key": "secret-bot-key",
                    "X-Bot-Platform": "discord",
                    "X-Bot-Platform-User-Id": "unknown_disc_user",
                },
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is False
        assert data["bot_api_key_valid"] is True
        assert data["bot_platform"] == "discord"
        assert data["bot_platform_user_id"] == "unknown_disc_user"


# ---------------------------------------------------------------------------
# No auth headers at all
# ---------------------------------------------------------------------------


class TestNoAuthHeaders:
    async def test_request_without_any_auth(self) -> None:
        app = _build_app()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(BOT_PATH)

        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is False
        assert data["bot_api_key_valid"] is False


# ---------------------------------------------------------------------------
# JWT takes precedence over API key
# ---------------------------------------------------------------------------


class TestAuthPrecedence:
    @patch("app.core.bot_auth_middleware.get_cache", new_callable=AsyncMock)
    @patch("app.core.bot_auth_middleware.set_cache", new_callable=AsyncMock)
    @patch(
        "app.utils.auth_utils.user_repository.get_by_platform_id",
        new_callable=AsyncMock,
    )
    @patch("app.core.bot_auth_middleware.verify_bot_session_token")
    @patch("app.core.bot_auth_middleware.settings")
    async def test_jwt_used_when_both_jwt_and_api_key_present(
        self,
        mock_settings: MagicMock,
        mock_verify: MagicMock,
        mock_platform: AsyncMock,
        mock_set_cache: AsyncMock,
        mock_get_cache: AsyncMock,
    ) -> None:
        """When both Bearer token and API key are present, JWT should win."""
        mock_settings.GAIA_BOT_API_KEY = "secret-bot-key"  # pragma: allowlist secret
        mock_verify.return_value = FAKE_JWT_PAYLOAD
        mock_get_cache.return_value = None
        mock_platform.return_value = FAKE_USER_DATA

        app = _build_app()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={
                    "Authorization": "Bearer jwt-token",
                    "X-Bot-API-Key": "secret-bot-key",
                    "X-Bot-Platform": "slack",
                    "X-Bot-Platform-User-Id": "slack_1",
                },
            )

        data = resp.json()
        assert data["authenticated"] is True
        # JWT authenticates via discord (from FAKE_JWT_PAYLOAD), not slack
        assert data["user"]["auth_provider"] == "bot:discord"

    @pytest.mark.regression
    @patch("app.core.bot_auth_middleware.get_cache", new_callable=AsyncMock)
    @patch("app.core.bot_auth_middleware.set_cache", new_callable=AsyncMock)
    @patch(
        "app.utils.auth_utils.user_repository.get_by_platform_id",
        new_callable=AsyncMock,
    )
    @patch("app.core.bot_auth_middleware.verify_bot_session_token")
    @patch("app.core.bot_auth_middleware.settings")
    async def test_jwt_fast_path_still_marks_the_bot_api_key_valid(
        self,
        mock_settings: MagicMock,
        mock_verify: MagicMock,
        mock_platform: AsyncMock,
        mock_set_cache: AsyncMock,
        mock_get_cache: AsyncMock,
    ) -> None:
        """A valid JWT must not hide a valid API key: verifying the key only when the JWT failed left bot_api_key_valid unset on the fast path, spuriously 401ing /bot/* and wasting a retry."""
        mock_settings.GAIA_BOT_API_KEY = "secret-bot-key"  # pragma: allowlist secret
        mock_verify.return_value = FAKE_JWT_PAYLOAD
        mock_get_cache.return_value = None
        mock_platform.return_value = FAKE_USER_DATA

        app = _build_app()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={
                    "Authorization": "Bearer jwt-token",
                    "X-Bot-API-Key": "secret-bot-key",
                    "X-Bot-Platform": "discord",
                    "X-Bot-Platform-User-Id": "disc_999",
                },
            )

        data = resp.json()
        assert data["authenticated"] is True
        assert data["bot_api_key_valid"] is True
        assert data["bot_platform"] == "discord"
        assert data["bot_platform_user_id"] == "disc_999"

    @patch("app.core.bot_auth_middleware.verify_bot_session_token")
    @patch("app.core.bot_auth_middleware.settings")
    async def test_jwt_fast_path_leaves_an_invalid_key_invalid(
        self,
        mock_settings: MagicMock,
        mock_verify: MagicMock,
    ) -> None:
        """The key is verified, not assumed — a wrong key stays rejected even when the JWT authenticated the user."""
        mock_settings.GAIA_BOT_API_KEY = "secret-bot-key"  # pragma: allowlist secret
        mock_verify.return_value = FAKE_JWT_PAYLOAD

        app = _build_app()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://test") as client:
            resp = await client.get(
                BOT_PATH,
                headers={
                    "Authorization": "Bearer jwt-token",
                    "X-Bot-API-Key": "wrong-key",
                },
            )

        assert resp.json()["bot_api_key_valid"] is False


# ---------------------------------------------------------------------------
# _verify_api_key edge: missing GAIA_BOT_API_KEY attribute
# ---------------------------------------------------------------------------


class TestVerifyApiKeyEdge:
    async def test_missing_attribute_on_settings(self) -> None:
        """When settings object has no GAIA_BOT_API_KEY attribute at all."""
        app = _build_app()

        with patch(
            "app.core.bot_auth_middleware.settings",
            new=MagicMock(spec=[]),
        ):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="https://test") as client:
                resp = await client.get(
                    BOT_PATH,
                    headers={"X-Bot-API-Key": "any-key"},
                )

        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is False


# ---------------------------------------------------------------------------
# A JWT that does not authenticate falls through to the API key
# ---------------------------------------------------------------------------

_KEY = "secret-bot-key"  # pragma: allowlist secret
_KEY_HEADERS = {
    "Authorization": "Bearer some-jwt",
    "X-Bot-API-Key": _KEY,
    "X-Bot-Platform": "telegram",
    "X-Bot-Platform-User-Id": "tg_123",
}


async def _get(headers: dict[str, str]) -> dict[str, Any]:
    async with AsyncClient(transport=ASGITransport(app=_build_app()), base_url="https://test") as c:
        body: dict[str, Any] = (await c.get(BOT_PATH, headers=headers)).json()
    return body


@patch("app.core.bot_auth_middleware.get_cache", AsyncMock(return_value=None))
@patch("app.core.bot_auth_middleware.set_cache", AsyncMock())
class TestAFailedJwtFallsThroughToTheApiKey:
    """Only a JWT that resolved a user may skip the platform lookup the API key makes."""

    @pytest.fixture(autouse=True)
    def _linked_on_telegram_only(self) -> Any:
        linked = {"tg_123": FAKE_USER_DATA.model_copy(update={"id": "user_tg"})}
        with (
            patch("app.core.bot_auth_middleware.settings") as mock_settings,
            patch(
                "app.utils.auth_utils.user_repository.get_by_platform_id",
                AsyncMock(side_effect=lambda _platform, user_id: linked.get(user_id)),
            ),
        ):
            mock_settings.GAIA_BOT_API_KEY = _KEY
            yield

    @pytest.mark.parametrize(
        "verify",
        [
            MagicMock(side_effect=InvalidTokenError("expired")),
            MagicMock(side_effect=RuntimeError("redis down")),
            # A valid token for a platform account no GAIA user is linked to.
            MagicMock(return_value=FAKE_JWT_PAYLOAD),
        ],
        ids=["rejected", "errored", "unlinked"],
    )
    async def test_the_api_key_still_authenticates_the_platform_user(
        self, verify: MagicMock
    ) -> None:
        with patch("app.core.bot_auth_middleware.verify_bot_session_token", verify):
            data = await _get(_KEY_HEADERS)

        assert data["authenticated"] is True
        assert data["user"]["user_id"] == "user_tg"

    async def test_a_jwt_that_errored_is_visible_in_the_wide_event(self) -> None:
        """Not a bad token but a failed lookup, so it must not pass as a routine rejection."""
        verify = MagicMock(side_effect=RuntimeError("redis down"))
        with (
            patch("app.core.bot_auth_middleware.verify_bot_session_token", verify),
            patch("app.core.bot_auth_middleware.log") as mock_log,
        ):
            await _get(_KEY_HEADERS)

        mock_log.warning.assert_called_once_with(
            f"{LogTag.API} Bot JWT authentication errored, trying API key",
            error="redis down",
            error_type="RuntimeError",
        )


class TestTheBotRequestsWideEvent:
    @patch("app.core.bot_auth_middleware.settings")
    async def test_a_refused_bot_request_names_its_platform_account_hashed(
        self, mock_settings: MagicMock
    ) -> None:
        """Refusals are what an operator traces; the raw platform id never reaches the log."""
        mock_settings.GAIA_BOT_API_KEY = "correct-key"  # pragma: allowlist secret
        with patch("app.core.bot_auth_middleware.log") as mock_log:
            await _get(
                {
                    "X-Bot-API-Key": "wrong-key",
                    "X-Bot-Platform": "discord",
                    "X-Bot-Platform-User-Id": "disc_1",
                }
            )

        stamped = [c.kwargs for c in mock_log.set.call_args_list]
        assert {"platform": "discord"} in stamped
        assert {"user_hash": hash_platform_user_id("disc_1")} in stamped
        assert "disc_1" not in repr(mock_log.mock_calls)

    async def test_a_request_without_the_bot_key_stamps_no_platform(self) -> None:
        """A bare header is anyone's claim; recording it would attribute the request to that account."""
        with patch("app.core.bot_auth_middleware.log") as mock_log:
            await _get({"X-Bot-Platform": "discord", "X-Bot-Platform-User-Id": "disc_1"})

        mock_log.set.assert_not_called()


async def test_bot_authentication_is_timed_as_the_turns_bot_auth_step() -> None:
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/bot/chat-stream",
            "query_string": b"",
            "headers": [],
            "state": {},
        }
    )
    timings = begin_turn_timings()
    with (
        patch.object(BotAuthMiddleware, "_authenticate_bearer", AsyncMock(return_value=False)),
        patch.object(BotAuthMiddleware, "_authenticate_api_key", new_callable=AsyncMock),
    ):
        await BotAuthMiddleware(app=MagicMock()).dispatch(
            request, AsyncMock(return_value=Response())
        )

    assert list(timings.steps) == [(TurnPhase.INGRESS, TurnStep.BOT_AUTH)]
