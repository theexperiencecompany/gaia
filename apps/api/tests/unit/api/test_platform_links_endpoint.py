"""Tests for app/api/v1/endpoints/platform_links.py."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
import pytest

from app.api.v1.middleware.tiered_rate_limiter import RateLimitExceededException
from app.config.settings import settings
from app.constants.cache import PLATFORM_LINK_TOKEN_PREFIX
from app.constants.chat import ConversationSource
from app.constants.integrations import ConnectEntry
from app.models.oauth_models import ConnectStart
from app.models.payment_models import PlanType
from app.models.platform_models import (
    DisconnectPlatformResponse,
    InitiatePlatformConnectResponse,
    PlatformLinkResult,
)
from app.models.user_models import (
    OnboardingNeed,
    OnboardingPreferences,
    OnboardingStatusResponse,
    UserDocument,
)
from app.services.delivery.chat_channel import ChatChannel
from app.services.photon.photon_client import PhotonUser
from app.services.platform_link_service import (
    IMESSAGE_REGISTRATION_FEATURE_KEY,
    PlatformAccountTakenError,
)
from app.utils.errors import AppError
from app.utils.log_identifiers import hash_platform_user_id
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnected, IntegrationDisconnected
from tests.conftest import FAKE_USER
from tests.helpers import last_await

pytestmark = pytest.mark.usefixtures("onboarding_finish_on_link")

BASE = "/api/v1/platform-links"
FAKE_USER_ID = FAKE_USER.user_id


# ---------------------------------------------------------------------------
# GET /platform-links
# ---------------------------------------------------------------------------


class TestGetPlatformLinks:
    @pytest.mark.asyncio
    async def test_success(self, client: AsyncClient) -> None:
        links = {
            "discord": {
                "platform": "discord",
                "platformUserId": "123",
                "username": "user",
                "displayName": "User",
                "connectedAt": "2024-01-01T00:00:00Z",
            }
        }
        with patch(
            "app.api.v1.endpoints.platform_links.PlatformLinkService.get_linked_platforms",
            new_callable=AsyncMock,
            return_value=links,
        ) as linked:
            resp = await client.get(BASE)

        linked.assert_awaited_once_with(FAKE_USER_ID)
        assert resp.status_code == 200
        assert "discord" in resp.json()["platform_links"]

    @pytest.mark.asyncio
    async def test_unauthenticated(self, unauthed_client: AsyncClient) -> None:
        resp = await unauthed_client.get(BASE)
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# POST /platform-links/code
# ---------------------------------------------------------------------------


class TestMintLinkCode:
    @staticmethod
    def _status() -> OnboardingStatusResponse:
        return OnboardingStatusResponse(
            completed=True,
            completed_at=None,
            phase=None,
            preferences=OnboardingPreferences(
                profession="founder",
                needs=[OnboardingNeed.INBOX, OnboardingNeed.FOUNDER_TEAM_UPDATES],
            ),
            first_message_conversation_id=None,
        )

    @pytest.mark.asyncio
    async def test_unauthenticated(self, unauthed_client: AsyncClient) -> None:
        resp = await unauthed_client.post(f"{BASE}/code")
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_mints_a_code_bound_to_the_caller(self, client: AsyncClient) -> None:
        with (
            patch(
                "app.api.v1.endpoints.platform_links.get_user_onboarding_status",
                new_callable=AsyncMock,
                return_value=self._status(),
            ) as mock_status,
            patch(
                "app.api.v1.endpoints.platform_links.mint_platform_link_code",
                new_callable=AsyncMock,
                return_value="CODE123",
            ) as mock_mint,
            patch(
                "app.api.v1.endpoints.platform_links.enforce_rate_limit", new_callable=AsyncMock
            ) as mock_limit,
        ):
            resp = await client.post(f"{BASE}/code")

        assert resp.status_code == 200
        body = resp.json()
        expected_message = (
            "I'm a founder. Inbox out of control, chasing team updates. Where do we start?"
        )
        assert body["code"] == "CODE123"
        assert body["first_message"] == expected_message
        assert body["handoff_text"] == f"{expected_message} #CODE123"
        # Bound to the session's user, not a client-supplied id; the code carries
        # answers, not a rendered string, since GAIA's side is composed at redeem.
        mock_mint.assert_awaited_once_with(FAKE_USER_ID, self._status().preferences)
        # The opening line is composed from THIS user's onboarding answers —
        # read for anyone else and the message describes the wrong person.
        mock_status.assert_awaited_once_with(FAKE_USER_ID)
        # The mint is charged to this user against the code quota, spelled
        # exactly: a different key bills a different (or no) budget.
        mock_limit.assert_awaited_once_with(FAKE_USER_ID, "platform_link_code")

    @pytest.mark.asyncio
    async def test_a_code_from_settings_only_asks_to_connect(self, client: AsyncClient) -> None:
        """Someone already using GAIA is not made to introduce themselves again."""
        with (
            patch(
                "app.api.v1.endpoints.platform_links.get_user_onboarding_status",
                new_callable=AsyncMock,
            ) as mock_status,
            patch(
                "app.api.v1.endpoints.platform_links.mint_platform_link_code",
                new_callable=AsyncMock,
                return_value="CODE123",
            ) as mock_mint,
            patch("app.api.v1.endpoints.platform_links.enforce_rate_limit", new_callable=AsyncMock),
            patch.object(settings, "TELEGRAM_BOT_USERNAME", "heygaia_bot"),
            patch.object(settings, "WHATSAPP_PHONE_NUMBER", "15551234567"),
        ):
            resp = await client.post(f"{BASE}/code", params={"origin": "settings"})

        assert resp.status_code == 200
        assert resp.json() == {
            "code": "CODE123",
            "expires_in": 1800,
            "first_message": "Connect GAIA",
            "handoff_text": "Connect GAIA #CODE123",
            "links": {
                "telegram": "https://t.me/heygaia_bot?start=CODE123",
                "whatsapp": "https://wa.me/15551234567?text=Connect%20GAIA%20%23CODE123",
            },
        }
        mock_mint.assert_awaited_once_with(FAKE_USER_ID, None)
        mock_status.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_links_carry_the_code(self, client: AsyncClient) -> None:
        with (
            patch(
                "app.api.v1.endpoints.platform_links.get_user_onboarding_status",
                new_callable=AsyncMock,
                return_value=self._status(),
            ),
            patch(
                "app.api.v1.endpoints.platform_links.mint_platform_link_code",
                new_callable=AsyncMock,
                return_value="CODE123",
            ),
            patch("app.api.v1.endpoints.platform_links.enforce_rate_limit", new_callable=AsyncMock),
            patch.object(settings, "TELEGRAM_BOT_USERNAME", "heygaia_bot"),
            patch.object(settings, "WHATSAPP_PHONE_NUMBER", "15551234567"),
        ):
            resp = await client.post(f"{BASE}/code")

        links = resp.json()["links"]
        assert links["telegram"] == "https://t.me/heygaia_bot?start=CODE123"
        # The whole URL, not just its ends: WhatsApp prefills the message body
        # from it, so a dropped or wrong first message ships an empty opener
        # while the prefix and the trailing code still look right.
        assert links["whatsapp"] == (
            "https://wa.me/15551234567?text=I%27m%20a%20founder.%20Inbox%20out%20of%20control%2C"
            "%20chasing%20team%20updates.%20Where%20do%20we%20start%3F%20%23CODE123"
        )

    @pytest.mark.asyncio
    async def test_mint_records_the_audit_trail_and_outcome(self, client: AsyncClient) -> None:
        """The code is a credential: issuing one names the actor, never the code."""
        with (
            patch(
                "app.api.v1.endpoints.platform_links.get_user_onboarding_status",
                new_callable=AsyncMock,
                return_value=self._status(),
            ),
            patch(
                "app.api.v1.endpoints.platform_links.mint_platform_link_code",
                new_callable=AsyncMock,
                return_value="CODE123",
            ),
            patch("app.api.v1.endpoints.platform_links.enforce_rate_limit", new_callable=AsyncMock),
            patch("app.api.v1.endpoints.platform_links.log") as mock_log,
        ):
            resp = await client.post(f"{BASE}/code")

        assert resp.status_code == 200
        mock_log.audit.assert_called_once_with("platform link code issued", actor=FAKE_USER_ID)
        mock_log.set.assert_any_call(
            user={"id": FAKE_USER_ID}, operation="mint_platform_link_code", origin="onboarding"
        )
        mock_log.set.assert_any_call(outcome="success")

    @pytest.mark.asyncio
    async def test_rate_limited(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.platform_links.enforce_rate_limit",
            new_callable=AsyncMock,
            side_effect=RateLimitExceededException(
                feature="platform_link_code",
                plan_required=PlanType.PRO.value,
                current_plan=PlanType.FREE.value,
            ),
        ):
            resp = await client.post(f"{BASE}/code")
        assert resp.status_code == 429


# ---------------------------------------------------------------------------
# POST /platform-links/{platform}
# ---------------------------------------------------------------------------


class TestLinkPlatform:
    @pytest.mark.asyncio
    async def test_invalid_platform(self, client: AsyncClient) -> None:
        resp = await client.post(f"{BASE}/invalid_platform", json={"token": "tok123"})
        assert resp.status_code == 400
        assert "Invalid platform" in resp.json()["message"]

    @pytest.mark.asyncio
    async def test_expired_token(self, client: AsyncClient) -> None:
        mock_redis = AsyncMock()
        mock_redis.hgetall = AsyncMock(return_value={})

        with patch("app.api.v1.endpoints.platform_links.redis_cache") as mock_cache:
            mock_cache.client = mock_redis
            resp = await client.post(f"{BASE}/discord", json={"token": "expired_tok"})

        assert resp.status_code == 400
        assert "expired" in resp.json()["message"].lower()

    @pytest.mark.asyncio
    async def test_missing_platform_user_id(self, client: AsyncClient) -> None:
        mock_redis = AsyncMock()
        mock_redis.hgetall = AsyncMock(return_value={"platform": "discord", "platform_user_id": ""})
        mock_redis.delete = AsyncMock()

        with patch("app.api.v1.endpoints.platform_links.redis_cache") as mock_cache:
            mock_cache.client = mock_redis
            resp = await client.post(f"{BASE}/discord", json={"token": "tok_no_uid"})

        assert resp.status_code == 400
        assert "Invalid token data" in resp.json()["message"]

    @pytest.mark.asyncio
    async def test_platform_mismatch(self, client: AsyncClient) -> None:
        mock_redis = AsyncMock()
        mock_redis.hgetall = AsyncMock(
            return_value={"platform": "slack", "platform_user_id": "U123"}
        )
        mock_redis.delete = AsyncMock()

        with patch("app.api.v1.endpoints.platform_links.redis_cache") as mock_cache:
            mock_cache.client = mock_redis
            resp = await client.post(f"{BASE}/discord", json={"token": "tok_mismatch"})

        assert resp.status_code == 400
        assert "mismatch" in resp.json()["message"].lower()

    @pytest.mark.asyncio
    async def test_successful_link(self, client: AsyncClient) -> None:
        mock_redis = AsyncMock()
        mock_redis.hgetall = AsyncMock(
            return_value={
                "platform": "discord",
                "platform_user_id": "DISC123",
                "username": "testuser",
                "display_name": "Test User",
            }
        )
        mock_redis.delete = AsyncMock()

        # is_new_link=False keeps this on the re-link path, so the assertions stay
        # about the response and not about the "connected" greeting side effect.
        link_result = PlatformLinkResult(
            status="linked",
            platform="discord",
            platform_user_id="DISC123",
            connected_at="2024-01-01T00:00:00Z",
            is_new_link=False,
        )

        with (
            patch("app.api.v1.endpoints.platform_links.redis_cache") as mock_cache,
            patch(
                "app.api.v1.endpoints.platform_links.PlatformLinkService.link_account",
                new_callable=AsyncMock,
                return_value=link_result,
            ) as mock_link_account,
            patch("app.services.platform_link_completion.capture") as mock_capture,
        ):
            mock_cache.client = mock_redis
            resp = await client.post(f"{BASE}/discord", json={"token": "valid_tok"})

        assert resp.status_code == 200
        # The whole payload: the client renders which account is connected and
        # since when, so a dropped or nulled field is a blank linked-accounts row.
        assert resp.json() == {
            "status": "linked",
            "platform": "discord",
            "platform_user_id": "DISC123",
            "connected_at": "2024-01-01T00:00:00Z",
        }
        # The link is written for THIS user, on THIS platform, for THIS platform
        # account — with the profile the token carried. Every one of those four
        # is load-bearing: swap or drop one and the link lands on the wrong row.
        mock_link_account.assert_awaited_once_with(
            FAKE_USER_ID,
            "discord",
            "DISC123",
            profile={"username": "testuser", "display_name": "Test User"},
        )
        # Re-linking an account the user already has is not a new connection,
        # so it is not captured — the count would otherwise track taps.
        mock_capture.assert_not_called()

    @pytest.mark.asyncio
    async def test_link_new_platform_captures_is_new_link_true(self, client: AsyncClient) -> None:
        """A fresh link reports is_new_link=True in the capture payload."""
        mock_redis = AsyncMock()
        mock_redis.hgetall = AsyncMock(
            return_value={
                "platform": "discord",
                "platform_user_id": "DISC123",
                "username": "testuser",
                "display_name": "Test User",
            }
        )
        mock_redis.delete = AsyncMock()
        link_result = PlatformLinkResult(
            status="linked",
            platform="discord",
            platform_user_id="DISC123",
            connected_at="2024-01-01T00:00:00Z",
            is_new_link=True,
        )

        with (
            patch("app.api.v1.endpoints.platform_links.redis_cache") as mock_cache,
            patch(
                "app.api.v1.endpoints.platform_links.PlatformLinkService.link_account",
                new_callable=AsyncMock,
                return_value=link_result,
            ),
            patch(
                "app.services.platform_link_completion.post_to_platform_chat",
                new_callable=AsyncMock,
            ) as mock_notify,
            patch("app.services.platform_link_completion.capture") as mock_capture,
        ):
            mock_cache.client = mock_redis
            resp = await client.post(f"{BASE}/discord", json={"token": "valid_tok"})

        assert resp.status_code == 200
        # The greeting goes out on the platform just linked, to the user who
        # linked it — argument order here decides who gets messaged where.
        greeting = last_await(mock_notify).kwargs
        assert greeting["channel"] == ChatChannel(ConversationSource.DISCORD, "DISC123")
        assert greeting["user"].user_id == FAKE_USER_ID
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER_ID), IntegrationConnected(integration_id="discord", is_new_link=True)
        )

    @pytest.mark.asyncio
    async def test_successful_link_schedules_account_sync_for_user(
        self, client: AsyncClient
    ) -> None:
        mock_redis = AsyncMock()
        mock_redis.hgetall = AsyncMock(
            return_value={"platform": "discord", "platform_user_id": "DISC123"}
        )
        mock_redis.delete = AsyncMock()
        link_result = PlatformLinkResult(
            status="linked",
            platform="discord",
            platform_user_id="DISC123",
            connected_at="2024-01-01T00:00:00Z",
            is_new_link=False,
        )

        with (
            patch("app.api.v1.endpoints.platform_links.redis_cache") as mock_cache,
            patch(
                "app.api.v1.endpoints.platform_links.PlatformLinkService.link_account",
                new_callable=AsyncMock,
                return_value=link_result,
            ),
            patch(
                "app.services.platform_link_completion.schedule_account_sync"
            ) as mock_schedule_sync,
            patch("app.api.v1.endpoints.platform_links.log") as mock_log,
        ):
            mock_cache.client = mock_redis
            resp = await client.post(f"{BASE}/discord", json={"token": "valid_tok"})

        assert resp.status_code == 200
        # The workspace projection must sync THIS user's files, not a null id.
        mock_schedule_sync.assert_called_once_with(FAKE_USER_ID)
        # A completed link is stamped on the wide event; without it a linked
        # account and a silently-failed one look identical in the logs.
        mock_log.set.assert_any_call(outcome="success")

    @pytest.mark.asyncio
    async def test_an_internal_failure_is_not_reported_as_an_ownership_conflict(
        self, client: AsyncClient
    ) -> None:
        """link_account's bare ValueError (empty id or missing user) is an internal fault, not the shared 409 that tells the user a stranger holds their account."""
        mock_redis = AsyncMock()
        mock_redis.hgetall = AsyncMock(
            return_value={"platform": "discord", "platform_user_id": "DISC_X"}
        )
        mock_redis.delete = AsyncMock()

        with (
            patch("app.api.v1.endpoints.platform_links.redis_cache") as mock_cache,
            patch(
                "app.api.v1.endpoints.platform_links.PlatformLinkService.link_account",
                new_callable=AsyncMock,
                side_effect=ValueError("User not found"),
            ),
        ):
            mock_cache.client = mock_redis
            resp = await client.post(f"{BASE}/discord", json={"token": "tok"})

        assert resp.status_code != 409

    async def test_link_conflict(self, client: AsyncClient) -> None:
        """A real ownership conflict returns 409."""
        mock_redis = AsyncMock()
        mock_redis.hgetall = AsyncMock(
            return_value={
                "platform": "discord",
                "platform_user_id": "DISC_DUP",
            }
        )
        mock_redis.delete = AsyncMock()

        with (
            patch("app.api.v1.endpoints.platform_links.redis_cache") as mock_cache,
            patch(
                "app.api.v1.endpoints.platform_links.PlatformLinkService.link_account",
                new_callable=AsyncMock,
                side_effect=PlatformAccountTakenError("already linked"),
            ),
            patch("app.services.platform_link_completion.log") as mock_log,
        ):
            mock_cache.client = mock_redis
            resp = await client.post(f"{BASE}/discord", json={"token": "dup_tok"})

        assert resp.status_code == 409
        # The person linking has to be told what went wrong and what to do —
        # the 409 body carries the service's reason, not a bare status code.
        assert resp.json() == {
            "message": "already linked",
            "why": "the platform account is already linked to a different GAIA account",
            "fix": "disconnect it from the other account, or link a different one",
            # The bots read this rather than inferring the reason from the 409,
            # which covers two conflicts with opposite fixes.
            "code": "platform_account_taken",
        }
        # A rejected link is an audit event: who tried, which platform account,
        # which provider, and why it was refused.
        mock_log.audit.assert_called_once_with(
            "platform account link rejected",
            actor=FAKE_USER_ID,
            resource=hash_platform_user_id("DISC_DUP"),
            provider="discord",
            # The specific conflict, not a bare ValueError — an audit line that
            # cannot tell the two 409s apart cannot answer which one fired.
            error_type="PlatformAccountTakenError",
            error="already linked",
        )

    @pytest.mark.asyncio
    async def test_conflict_leaves_the_token_redeemable(self, client: AsyncClient) -> None:
        """A refused link must not spend the token its own message asks the user to retry with, or the retry gets "Invalid or expired link token"."""
        mock_redis = AsyncMock()
        mock_redis.hgetall = AsyncMock(
            return_value={"platform": "discord", "platform_user_id": "DISC_DUP"}
        )
        mock_redis.delete = AsyncMock()

        with (
            patch("app.api.v1.endpoints.platform_links.redis_cache") as mock_cache,
            patch(
                "app.api.v1.endpoints.platform_links.PlatformLinkService.link_account",
                new_callable=AsyncMock,
                side_effect=PlatformAccountTakenError("already linked"),
            ),
        ):
            mock_cache.client = mock_redis
            resp = await client.post(f"{BASE}/discord", json={"token": "dup_tok"})

        assert resp.status_code == 409
        mock_redis.delete.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_successful_link_consumes_the_token(self, client: AsyncClient) -> None:
        """Single-use is still single-use: the token is spent once the link is written."""
        mock_redis = AsyncMock()
        mock_redis.hgetall = AsyncMock(
            return_value={"platform": "discord", "platform_user_id": "DISC123"}
        )
        mock_redis.delete = AsyncMock()

        with (
            patch("app.api.v1.endpoints.platform_links.redis_cache") as mock_cache,
            patch(
                "app.api.v1.endpoints.platform_links.PlatformLinkService.link_account",
                new_callable=AsyncMock,
                return_value=PlatformLinkResult(
                    status="linked",
                    platform="discord",
                    platform_user_id="DISC123",
                    connected_at="2024-01-01T00:00:00Z",
                    is_new_link=False,
                ),
            ),
        ):
            mock_cache.client = mock_redis
            resp = await client.post(f"{BASE}/discord", json={"token": "tok"})

        assert resp.status_code == 200
        mock_redis.delete.assert_awaited_once_with(f"{PLATFORM_LINK_TOKEN_PREFIX}:tok")

    @pytest.mark.asyncio
    async def test_unauthenticated(self, unauthed_client: AsyncClient) -> None:
        resp = await unauthed_client.post(f"{BASE}/discord", json={"token": "t"})
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# DELETE /platform-links/{platform}
# ---------------------------------------------------------------------------


class TestDisconnectPlatform:
    @pytest.mark.asyncio
    async def test_invalid_platform(self, client: AsyncClient) -> None:
        resp = await client.delete(f"{BASE}/badplatform")
        assert resp.status_code == 400
        assert "Invalid platform" in resp.json()["message"]

    @pytest.mark.asyncio
    async def test_successful_disconnect_clears_cache(self, client: AsyncClient) -> None:
        existing = {"discord": {"platformUserId": "DISC999", "username": "u"}}
        mock_redis = AsyncMock()
        mock_redis.delete = AsyncMock()

        with (
            patch(
                "app.api.v1.endpoints.platform_links.PlatformLinkService.get_linked_platforms",
                new_callable=AsyncMock,
                return_value=existing,
            ),
            patch(
                "app.api.v1.endpoints.platform_links.PlatformLinkService.unlink_account",
                new_callable=AsyncMock,
                return_value={"status": "disconnected", "platform": "discord"},
            ),
            patch("app.services.platform_link_service.redis_cache") as mock_cache,
            patch("app.services.platform_link_service.capture") as mock_capture,
        ):
            mock_cache.client = mock_redis
            resp = await client.delete(f"{BASE}/discord")

        assert resp.status_code == 200
        assert resp.json()["status"] == "disconnected"
        mock_redis.delete.assert_called_once_with("bot_user:discord:DISC999")
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER_ID), IntegrationDisconnected(integration_id="discord")
        )

    @pytest.mark.asyncio
    async def test_disconnect_resolves_the_link_for_the_authenticated_user(
        self, client: AsyncClient
    ) -> None:
        with (
            patch(
                "app.api.v1.endpoints.platform_links.disconnect_platform_account",
                new_callable=AsyncMock,
                return_value=DisconnectPlatformResponse(status="disconnected", platform="discord"),
            ) as mock_disconnect,
            patch("app.api.v1.endpoints.platform_links.schedule_account_sync"),
        ):
            resp = await client.delete(f"{BASE}/discord")

        assert resp.status_code == 200
        # The unlink must run against THIS user's account, for THIS platform.
        assert last_await(mock_disconnect).args == (FAKE_USER_ID, "discord")

    @pytest.mark.asyncio
    async def test_disconnect_schedules_account_sync_for_the_user(
        self, client: AsyncClient
    ) -> None:
        with (
            patch(
                "app.api.v1.endpoints.platform_links.disconnect_platform_account",
                new_callable=AsyncMock,
                return_value=DisconnectPlatformResponse(status="disconnected", platform="discord"),
            ),
            patch(
                "app.api.v1.endpoints.platform_links.schedule_account_sync"
            ) as mock_schedule_sync,
        ):
            resp = await client.delete(f"{BASE}/discord")

        assert resp.status_code == 200
        mock_schedule_sync.assert_called_once_with(FAKE_USER_ID)

    @pytest.mark.asyncio
    async def test_disconnect_propagates_service_apperror_with_why_and_fix(
        self, client: AsyncClient
    ) -> None:
        """The endpoint re-raises the service's AppError rather than rebuilding an HTTPException, so status, message, why, and fix all survive to the client."""
        with (
            patch(
                "app.api.v1.endpoints.platform_links.disconnect_platform_account",
                new_callable=AsyncMock,
                side_effect=AppError(
                    message="Platform not linked",
                    why="No link record exists for this user and platform",
                    fix="Check account/linked-accounts for what is actually connected",
                    status_code=404,
                ),
            ),
            patch("app.api.v1.endpoints.platform_links.schedule_account_sync"),
        ):
            resp = await client.delete(f"{BASE}/discord")

        assert resp.status_code == 404
        assert resp.json() == {
            "message": "Platform not linked",
            "why": "No link record exists for this user and platform",
            "fix": "Check account/linked-accounts for what is actually connected",
        }

    @pytest.mark.asyncio
    async def test_disconnect_records_success_outcome(self, client: AsyncClient) -> None:
        with (
            patch(
                "app.api.v1.endpoints.platform_links.disconnect_platform_account",
                new_callable=AsyncMock,
                return_value=DisconnectPlatformResponse(status="disconnected", platform="discord"),
            ),
            patch("app.api.v1.endpoints.platform_links.schedule_account_sync"),
            patch("app.api.v1.endpoints.platform_links.log") as mock_log,
        ):
            resp = await client.delete(f"{BASE}/discord")

        assert resp.status_code == 200
        mock_log.set.assert_any_call(outcome="success")

    @pytest.mark.asyncio
    async def test_disconnect_no_existing_entry_returns_404(self, client: AsyncClient) -> None:
        """Disconnecting a never-linked platform is an error, not a silent no-op."""
        with patch(
            "app.services.platform_link_service.PlatformLinkService.get_linked_platforms",
            new_callable=AsyncMock,
            return_value={},
        ):
            resp = await client.delete(f"{BASE}/discord")

        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_unlink_not_found(self, client: AsyncClient) -> None:
        """ValueError from unlink_account returns 404."""
        with (
            patch(
                "app.api.v1.endpoints.platform_links.PlatformLinkService.get_linked_platforms",
                new_callable=AsyncMock,
                return_value={},
            ),
            patch(
                "app.api.v1.endpoints.platform_links.PlatformLinkService.unlink_account",
                new_callable=AsyncMock,
                side_effect=ValueError("not linked"),
            ),
        ):
            resp = await client.delete(f"{BASE}/discord")

        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_unauthenticated(self, unauthed_client: AsyncClient) -> None:
        resp = await unauthed_client.delete(f"{BASE}/discord")
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# POST /platform-links/{platform}/connect
# ---------------------------------------------------------------------------


class TestInitiatePlatformConnect:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("client_type", "start"),
        [
            ("web", ConnectStart(entry=ConnectEntry.WEB)),
            ("desktop", ConnectStart(entry=ConnectEntry.DESKTOP, through_link=True)),
            ("mobile", ConnectStart(entry=ConnectEntry.PHONE, through_link=True)),
        ],
    )
    async def test_the_apps_link_through_gaias_page_and_a_browser_tab_directly(
        self, client: AsyncClient, client_type: str, start: ConnectStart
    ) -> None:
        answer = InitiatePlatformConnectResponse(auth_type="oauth", auth_url="https://x.example")
        with patch(
            "app.api.v1.endpoints.platform_links.start_platform_connect",
            AsyncMock(return_value=answer),
        ) as connect:
            await client.post(
                f"{BASE}/slack/connect", json={}, headers={"X-Client-Type": client_type}
            )

        assert connect.await_args is not None
        assert connect.await_args.args == (FAKE_USER_ID, "slack")
        assert connect.await_args.kwargs["start"] == start

    async def test_invalid_platform(self, client: AsyncClient) -> None:
        resp = await client.post(f"{BASE}/badplatform/connect", json={})
        assert resp.status_code == 400
        assert "Invalid platform" in resp.json()["message"]

    @pytest.mark.asyncio
    async def test_discord_oauth(self, client: AsyncClient) -> None:
        with (
            patch("app.services.platform_link_service.settings") as mock_settings,
            patch(
                "app.services.platform_link_service.create_oauth_state",
                new_callable=AsyncMock,
                return_value="state123",
            ),
        ):
            mock_settings.DISCORD_OAUTH_CLIENT_ID = "discord_client_id"
            mock_settings.DISCORD_OAUTH_REDIRECT_URI = "http://localhost/callback"
            resp = await client.post(f"{BASE}/discord/connect", json={})

        assert resp.status_code == 200
        body = resp.json()
        assert body["auth_type"] == "oauth"
        assert "discord.com" in body["auth_url"]
        assert "state123" in body["auth_url"]

    @pytest.mark.asyncio
    async def test_slack_oauth(self, client: AsyncClient) -> None:
        with (
            patch("app.services.platform_link_service.settings") as mock_settings,
            patch(
                "app.services.platform_link_service.create_oauth_state",
                new_callable=AsyncMock,
                return_value="slack_state",
            ),
        ):
            mock_settings.DISCORD_OAUTH_CLIENT_ID = None
            mock_settings.SLACK_OAUTH_CLIENT_ID = "slack_client_id"
            mock_settings.SLACK_OAUTH_REDIRECT_URI = "http://localhost/slack/callback"
            resp = await client.post(f"{BASE}/slack/connect", json={})

        assert resp.status_code == 200
        body = resp.json()
        assert body["auth_type"] == "oauth"
        assert "slack.com" in body["auth_url"]

    @pytest.mark.asyncio
    async def test_telegram_manual(self, client: AsyncClient) -> None:
        with patch("app.services.platform_link_service.settings") as mock_settings:
            mock_settings.DISCORD_OAUTH_CLIENT_ID = None
            mock_settings.SLACK_OAUTH_CLIENT_ID = None
            mock_settings.telegram_bot_username = "my_gaia_bot"
            resp = await client.post(f"{BASE}/telegram/connect", json={})

        assert resp.status_code == 200
        body = resp.json()
        assert body["auth_type"] == "manual"
        assert "my_gaia_bot" in body["instructions"]
        assert body["action_link"] == "https://t.me/my_gaia_bot"

    @pytest.mark.asyncio
    async def test_telegram_without_a_bot_is_501(self, client: AsyncClient) -> None:
        with patch("app.services.platform_link_service.settings") as mock_settings:
            mock_settings.DISCORD_OAUTH_CLIENT_ID = None
            mock_settings.SLACK_OAUTH_CLIENT_ID = None
            mock_settings.telegram_bot_username = None
            resp = await client.post(f"{BASE}/telegram/connect", json={})

        assert resp.status_code == 501

    @pytest.mark.asyncio
    async def test_whatsapp_manual(self, client: AsyncClient) -> None:
        """WhatsApp uses manual flow (no OAuth) -> 200 with instructions."""
        with patch("app.services.platform_link_service.settings") as mock_settings:
            mock_settings.DISCORD_OAUTH_CLIENT_ID = None
            mock_settings.SLACK_OAUTH_CLIENT_ID = None
            mock_settings.WHATSAPP_PHONE_NUMBER = "15551234567"
            resp = await client.post(f"{BASE}/whatsapp/connect", json={})

        assert resp.status_code == 200
        body = resp.json()
        assert body["auth_type"] == "manual"
        assert "WhatsApp" in body["instructions"]
        assert body["action_link"] == "https://wa.me/15551234567"

    @pytest.mark.asyncio
    async def test_connect_records_outcome_and_auth_type_in_event(
        self, client: AsyncClient
    ) -> None:
        with (
            patch("app.services.platform_link_service.settings") as mock_settings,
            patch("app.api.v1.endpoints.platform_links.log") as mock_log,
        ):
            mock_settings.DISCORD_OAUTH_CLIENT_ID = None
            mock_settings.SLACK_OAUTH_CLIENT_ID = None
            mock_settings.telegram_bot_username = "gaia_bot"
            resp = await client.post(f"{BASE}/telegram/connect", json={})

        assert resp.status_code == 200
        mock_log.set.assert_any_call(outcome="success", auth_type="manual")

    @pytest.mark.asyncio
    async def test_unauthenticated(self, unauthed_client: AsyncClient) -> None:
        resp = await unauthed_client.post(f"{BASE}/discord/connect", json={})
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# iMessage premium gate
# ---------------------------------------------------------------------------

PLAN_PATCH = "app.services.platform_link_service.payment_service.get_cached_plan_type"


class TestImessagePremiumGate:
    @pytest.fixture(autouse=True)
    def nothing_linked(self) -> Iterator[None]:
        with patch("app.services.platform_link_service.user_repository") as repo:
            repo.get_by_platform_id = AsyncMock(return_value=None)
            repo.get = AsyncMock(return_value=UserDocument(email="test@example.com"))
            yield

    @pytest.mark.asyncio
    async def test_free_user_link_returns_429_upsell(self, client: AsyncClient) -> None:
        with patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.FREE) as mock_plan:
            resp = await client.post(f"{BASE}/imessage", json={"token": "tok123"})

        assert resp.status_code == 429
        mock_plan.assert_awaited_once_with(FAKE_USER_ID)
        body = resp.json()
        assert body["plan_required"] == "pro"
        assert body["current_plan"] == "free"

    @pytest.mark.asyncio
    async def test_free_user_connect_returns_429_upsell(self, client: AsyncClient) -> None:
        with patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.FREE) as mock_plan:
            resp = await client.post(f"{BASE}/imessage/connect", json={"phone": "+15551234567"})

        assert resp.status_code == 429
        mock_plan.assert_awaited_once_with(FAKE_USER_ID)
        assert resp.json()["plan_required"] == "pro"

    @pytest.mark.asyncio
    async def test_pro_user_link_passes_gate(self, client: AsyncClient) -> None:
        mock_redis = AsyncMock()
        mock_redis.hgetall = AsyncMock(return_value={})

        with (
            patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.PRO),
            patch("app.api.v1.endpoints.platform_links.redis_cache") as mock_cache,
        ):
            mock_cache.client = mock_redis
            resp = await client.post(f"{BASE}/imessage", json={"token": "tok123"})

        # Gate passed; the request proceeds to token redemption and fails there.
        assert resp.status_code == 400
        assert "expired" in resp.json()["message"].lower()

    @pytest.mark.asyncio
    async def test_free_user_can_still_disconnect(self, client: AsyncClient) -> None:
        entry = {
            "platform": "imessage",
            "platformUserId": "+15551234567",
            "username": None,
            "displayName": None,
            "connectedAt": "2026-01-01T00:00:00Z",
        }
        with (
            patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.FREE),
            patch(
                "app.api.v1.endpoints.platform_links.PlatformLinkService.get_linked_platforms",
                new_callable=AsyncMock,
                return_value={"imessage": entry},
            ),
            patch(
                "app.api.v1.endpoints.platform_links.PlatformLinkService.unlink_account",
                new_callable=AsyncMock,
                return_value=DisconnectPlatformResponse(status="disconnected", platform="imessage"),
            ),
            patch("app.services.platform_link_service.redis_cache") as mock_cache,
        ):
            mock_cache.client = AsyncMock()
            resp = await client.delete(f"{BASE}/imessage")

        assert resp.status_code == 200
        assert resp.json()["status"] == "disconnected"

    @pytest.mark.asyncio
    async def test_pro_user_connect_missing_phone_422(self, client: AsyncClient) -> None:
        with patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.PRO):
            resp = await client.post(f"{BASE}/imessage/connect", json={})

        assert resp.status_code == 422
        body = resp.json()
        assert body["message"] == (
            "A phone number in E.164 format (e.g. +15551234567) is required for iMessage."
        )
        # The endpoint re-raises AppError, so the actionable fix survives.
        assert body["fix"] == "Pass a phone number in E.164 format (e.g. +15551234567)"

    @pytest.mark.asyncio
    async def test_pro_user_connect_malformed_phone_422(self, client: AsyncClient) -> None:
        with (
            patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.PRO),
            patch(
                "app.services.platform_link_service.register_shared_user",
                new_callable=AsyncMock,
            ) as mock_register,
        ):
            resp = await client.post(f"{BASE}/imessage/connect", json={"phone": "555-1234"})

        assert resp.status_code == 422
        mock_register.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_connect_phone_never_in_url(self, client: AsyncClient) -> None:
        with patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.PRO):
            resp = await client.get(f"{BASE}/imessage/connect", params={"phone": "+15551234567"})

        assert resp.status_code == 405

    @pytest.mark.asyncio
    async def test_pro_user_connect_returns_photon_deep_link(self, client: AsyncClient) -> None:
        photon_user = PhotonUser(
            id="pu_123", phoneNumber="+15551234567", assignedPhoneNumber="+14155955082"
        )
        with (
            patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.PRO),
            patch(
                "app.services.platform_link_service.register_shared_user",
                new_callable=AsyncMock,
                return_value=photon_user,
            ) as mock_register,
            patch(
                "app.services.platform_link_service.register_pending_imessage_number",
                new_callable=AsyncMock,
            ),
            patch("app.services.platform_link_service.log") as mock_log,
        ):
            resp = await client.post(f"{BASE}/imessage/connect", json={"phone": "+15551234567"})

        assert resp.status_code == 200
        mock_log.audit.assert_called_once_with(
            "imessage number registered for linking", actor=FAKE_USER_ID, provider="imessage"
        )
        body = resp.json()
        assert body["auth_type"] == "manual"
        assert body["auth_url"] is None
        assert body["instructions"] == (
            "Text /auth to your GAIA iMessage number from the phone you just registered."
        )
        assert body["action_link"] == "https://spectrum.photon.codes/users/pu_123/redirect"
        mock_register.assert_awaited_once_with("+15551234567")

    @pytest.mark.regression
    @pytest.mark.asyncio
    async def test_pro_user_connect_returns_the_number_to_text(self, client: AsyncClient) -> None:
        """The deep link is an Apple-only sms: URL that opens a blank tab on desktop, so the number to text must also reach the client as data."""
        photon_user = PhotonUser(
            id="pu_123", phoneNumber="+15551234567", assignedPhoneNumber="+14155955082"
        )
        with (
            patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.PRO),
            patch(
                "app.services.platform_link_service.register_shared_user",
                new_callable=AsyncMock,
                return_value=photon_user,
            ),
            patch(
                "app.services.platform_link_service.register_pending_imessage_number",
                new_callable=AsyncMock,
            ),
        ):
            resp = await client.post(f"{BASE}/imessage/connect", json={"phone": "+15551234567"})

        assert resp.status_code == 200
        assert resp.json()["contact_number"] == "+14155955082"

    @pytest.mark.asyncio
    async def test_pro_user_connect_charges_registration_quota(self, client: AsyncClient) -> None:
        photon_user = PhotonUser(
            id="pu_123", phoneNumber="+15551234567", assignedPhoneNumber="+14155955082"
        )
        with (
            patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.PRO),
            patch(
                "app.services.platform_link_service.enforce_rate_limit", new_callable=AsyncMock
            ) as mock_limit,
            patch(
                "app.services.platform_link_service.register_shared_user",
                new_callable=AsyncMock,
                return_value=photon_user,
            ),
            patch(
                "app.services.platform_link_service.register_pending_imessage_number",
                new_callable=AsyncMock,
            ),
        ):
            resp = await client.post(f"{BASE}/imessage/connect", json={"phone": "+15551234567"})

        assert resp.status_code == 200
        mock_limit.assert_awaited_once_with(FAKE_USER_ID, IMESSAGE_REGISTRATION_FEATURE_KEY)

    @pytest.mark.asyncio
    async def test_connect_over_registration_quota_returns_429(self, client: AsyncClient) -> None:
        with (
            patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.PRO),
            patch(
                "app.services.platform_link_service.enforce_rate_limit",
                new_callable=AsyncMock,
                side_effect=RateLimitExceededException(
                    feature=IMESSAGE_REGISTRATION_FEATURE_KEY, current_plan="pro"
                ),
            ),
            patch(
                "app.services.platform_link_service.register_shared_user", new_callable=AsyncMock
            ) as mock_register,
        ):
            resp = await client.post(f"{BASE}/imessage/connect", json={"phone": "+15551234567"})

        assert resp.status_code == 429
        assert resp.json()["feature"] == IMESSAGE_REGISTRATION_FEATURE_KEY
        mock_register.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_pro_user_connect_records_the_pending_registration(
        self, client: AsyncClient
    ) -> None:
        """Unrecorded, an abandoned registration holds its pool seat forever."""
        photon_user = PhotonUser(
            id="pu_123", phoneNumber="+15551234567", assignedPhoneNumber="+14155955082"
        )
        with (
            patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.PRO),
            patch("app.services.platform_link_service.enforce_rate_limit", new_callable=AsyncMock),
            patch(
                "app.services.platform_link_service.register_shared_user",
                new_callable=AsyncMock,
                return_value=photon_user,
            ),
            patch(
                "app.services.platform_link_service.register_pending_imessage_number",
                new_callable=AsyncMock,
            ) as mock_pending,
        ):
            resp = await client.post(f"{BASE}/imessage/connect", json={"phone": "+15551234567"})

        assert resp.status_code == 200
        # Both arguments: a pending record filed under the wrong user is a leak
        # the sweep can still reap, but the swap-on-reconnect path never sees.
        assert last_await(mock_pending).args == (FAKE_USER_ID, "+15551234567")

    @pytest.mark.asyncio
    async def test_other_platform_connect_is_not_throttled(self, client: AsyncClient) -> None:
        with (
            patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.PRO),
            patch(
                "app.services.platform_link_service.enforce_rate_limit", new_callable=AsyncMock
            ) as mock_limit,
            patch("app.services.platform_link_service.settings") as mock_settings,
        ):
            mock_settings.DISCORD_OAUTH_CLIENT_ID = None
            mock_settings.SLACK_OAUTH_CLIENT_ID = None
            mock_settings.telegram_bot_username = "gaia_bot"
            resp = await client.post(f"{BASE}/telegram/connect", json={})

        assert resp.status_code == 200
        mock_limit.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_free_user_other_platforms_unaffected(self, client: AsyncClient) -> None:
        with (
            patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.FREE),
            patch("app.services.platform_link_service.settings") as mock_settings,
        ):
            mock_settings.DISCORD_OAUTH_CLIENT_ID = None
            mock_settings.SLACK_OAUTH_CLIENT_ID = None
            mock_settings.telegram_bot_username = "gaia_bot"
            resp = await client.post(f"{BASE}/telegram/connect", json={})

        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# POST /platform-links/{platform}/conversation
# ---------------------------------------------------------------------------


class TestOpenPlatformChat:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("platform", ["telegram", "whatsapp", "imessage"])
    async def test_returns_the_linked_platform_conversation(
        self, client: AsyncClient, platform: str
    ) -> None:
        with (
            patch(
                "app.api.v1.endpoints.platform_links.open_platform_chat",
                new_callable=AsyncMock,
                return_value=f"conv-{platform}",
            ) as mock_open,
            patch("app.api.v1.endpoints.platform_links.log") as mock_log,
        ):
            resp = await client.post(f"{BASE}/{platform}/conversation")

        assert resp.status_code == 200
        assert resp.json() == {"conversation_id": f"conv-{platform}"}
        mock_open.assert_awaited_once_with(FAKE_USER_ID, platform, FAKE_USER)
        mock_log.set.assert_any_call(
            user={"id": FAKE_USER_ID}, operation="open_platform_chat", platform=platform
        )
        mock_log.set_ns.assert_any_call(
            "platform", conversation_id=f"conv-{platform}", outcome="success"
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("platform", ["slack", "discord"])
    async def test_rejects_a_platform_without_a_chat(
        self, client: AsyncClient, platform: str
    ) -> None:
        with patch(
            "app.api.v1.endpoints.platform_links.open_platform_chat",
            new_callable=AsyncMock,
        ) as mock_open:
            resp = await client.post(f"{BASE}/{platform}/conversation")

        assert resp.status_code == 404
        assert resp.json() == {
            "message": f"{platform} has no chat to open",
            "fix": "Open chats for Telegram, WhatsApp or iMessage only",
        }
        mock_open.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_unauthenticated(self, unauthed_client: AsyncClient) -> None:
        resp = await unauthed_client.post(f"{BASE}/telegram/conversation")
        assert resp.status_code == 401
