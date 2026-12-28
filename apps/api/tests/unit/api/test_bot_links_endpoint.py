"""Unit tests for the bot platform-linking endpoints.

Split out of test_bot_endpoint.py to match the route split: these cover
app/api/v1/endpoints/bot_links.py (create-link-token, the offer, redeem and
decline of a one-tap code, link-token-info). Assertions are unchanged from the original module — only the
patch targets moved with the code.
"""

from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException, Request
from httpx import AsyncClient
import pytest
from redis.exceptions import RedisError

from app.config.settings import settings
from app.constants.auth import AUDIT_ACTOR_BOT_API, AUDIT_ACTOR_UNAUTHENTICATED
from app.constants.cache import (
    PLATFORM_LINK_CODE_TTL,
    PLATFORM_LINK_TOKEN_PREFIX,
    PLATFORM_LINK_TOKEN_TTL,
)
from app.models.bot_models import (
    CreateLinkTokenRequest,
    CreateLinkTokenResponse,
    LinkOfferAnswerRequest,
    OfferLinkCodeRequest,
)
from app.models.conversation_log_models import Entry, Notice, UserMessage
from app.models.payment_models import PlanType
from app.models.platform_models import PlatformLinkCompletion, PlatformLinkResult
from app.models.user_models import (
    AuthenticatedUser,
    OnboardingNeed,
    OnboardingPreferences,
    UserDocument,
)
from app.services.conversation.runtime import install_runtime_ports
from app.services.outbound_delivery import OutboundResult
from app.services.platform_link_code_service import LinkCodeClaim, PlatformLinkCodePayload
from app.services.platform_link_completion import PostLinkSideEffectError
from app.services.platform_link_service import (
    AccountHasDifferentPlatformError,
    PlatformAccountTakenError,
)
from app.utils.errors import AppError
from app.utils.log_identifiers import hash_platform_user_id
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER
from shared.py.wide_events import log, log_context
from tests.helpers import last_await
from tests.unit.services.conversation.runtime_doubles import Runtime

from app.api.v1.endpoints.bot_links import (  # isort: skip
    _persist_first_contact,
    create_link_token,
    decline_link_code,
    get_link_token_info,
    offer_link_code,
    redeem_link_code,
)

pytestmark = pytest.mark.usefixtures("onboarding_finish_on_link")

BOT_BASE = "/api/v1/bot"
PLAN_PATCH = "app.services.platform_link_service.payment_service.get_cached_plan_type"


def _make_request(**state_kwargs: object) -> MagicMock:
    """Build a fake Request whose .state carries bot auth attributes."""
    state = MagicMock()
    state.bot_api_key_valid = state_kwargs.get("bot_api_key_valid", True)
    state.bot_platform = state_kwargs.get("bot_platform")
    state.bot_platform_user_id = state_kwargs.get("bot_platform_user_id")
    state.user = state_kwargs.get("user")
    state.authenticated = state_kwargs.get("authenticated", False)
    return state


_CREATE_BODY = CreateLinkTokenRequest(platform="discord", platform_user_id="user123")
#: The bot headers naming the account that body is for.
_CREATOR = {"bot_platform": "discord", "bot_platform_user_id": "user123"}


async def _as_creator(request: Request) -> None:
    """Stand in for the middleware's record of which account the bot acts for."""
    request.state.bot_platform = _CREATOR["bot_platform"]
    request.state.bot_platform_user_id = _CREATOR["bot_platform_user_id"]


async def _create_link_token(
    body: CreateLinkTokenRequest, redis_client: AsyncMock, **state: object
) -> tuple[CreateLinkTokenResponse | HTTPException, dict[str, object]]:
    """Run the handler inside a wide-event boundary.

    Returns the response — or the HTTPException the header guard raised —
    together with the wide event the call stamped, so a test can assert the
    refusal and its audit trail in one place.
    """
    request = MagicMock()
    request.state = _make_request(**(_CREATOR | state))
    with (
        patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()),
        patch("app.api.v1.endpoints.bot_links.redis_cache") as mock_cache,
    ):
        mock_cache.client = redis_client
        async with log_context("create_link_token_test"):
            result: CreateLinkTokenResponse | HTTPException
            try:
                result = await create_link_token(request, body)
            except HTTPException as exc:
                result = exc
            return result, dict(log.get())


@pytest.fixture(autouse=True)
def _pro_plan_by_default():
    """GAIA is paid-only: default every test in this file to a paying user."""
    with patch(PLAN_PATCH, new_callable=AsyncMock, return_value=PlanType.PRO):
        yield


# ---------------------------------------------------------------------------
# POST /bot/create-link-token
# ---------------------------------------------------------------------------


class TestCreateLinkToken:
    """POST /api/v1/bot/create-link-token."""

    @patch("app.api.v1.endpoints.bot_links.redis_cache")
    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_creator,
    )
    async def test_create_link_token_success(
        self,
        mock_auth: AsyncMock,
        mock_redis: MagicMock,
        client: AsyncClient,
    ):
        mock_redis.client = AsyncMock()
        response = await client.post(
            f"{BOT_BASE}/create-link-token",
            json={
                "platform": "discord",
                "platform_user_id": "user123",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert "token" in data
        assert "auth_url" in data

    @patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new_callable=AsyncMock)
    async def test_create_link_token_validation_error(
        self,
        mock_auth: AsyncMock,
        client: AsyncClient,
    ):
        """Missing required fields returns 422."""
        response = await client.post(
            f"{BOT_BASE}/create-link-token",
            json={},
        )
        assert response.status_code == 422

    async def test_create_link_token_no_api_key(self, client: AsyncClient):
        """Without bot_api_key_valid on request.state, require_bot_api_key raises 401."""
        response = await client.post(
            f"{BOT_BASE}/create-link-token",
            json={"platform": "discord", "platform_user_id": "u1"},
        )
        assert response.status_code == 401

    async def test_the_minted_token_is_the_one_stored_and_the_one_in_the_auth_url(self):
        """The token, the confirmation lookup, and the Redis key must all be the same string, under the TTL that keeps the link short-lived."""
        redis_client = AsyncMock()
        response, _ = await _create_link_token(_CREATE_BODY, redis_client)

        assert isinstance(response, CreateLinkTokenResponse)
        assert response.token
        assert (
            response.auth_url
            == f"{settings.FRONTEND_URL}/auth/link-platform?platform=discord&token={response.token}"
        )
        redis_client.hset.assert_awaited_once_with(
            f"{PLATFORM_LINK_TOKEN_PREFIX}:{response.token}",
            mapping={"platform": "discord", "platform_user_id": "user123"},
        )
        redis_client.expire.assert_awaited_once_with(
            f"{PLATFORM_LINK_TOKEN_PREFIX}:{response.token}", PLATFORM_LINK_TOKEN_TTL
        )

    async def test_the_token_is_minted_with_the_full_32_bytes_of_entropy(self):
        """link-token-info is unauthenticated, so the token's width alone stands between a probe and someone's pending link — the response shape never changes."""
        redis_client = AsyncMock()

        with patch(
            "app.api.v1.endpoints.bot_links.secrets.token_urlsafe", return_value="TOKEN"
        ) as mock_token:
            response, _ = await _create_link_token(_CREATE_BODY, redis_client)

        mock_token.assert_called_once_with(32)
        assert isinstance(response, CreateLinkTokenResponse)
        assert response.token == "TOKEN"

    async def test_two_calls_mint_two_different_tokens(self):
        """A reused token would let one bot user's link be redeemed as another's."""
        first, _ = await _create_link_token(_CREATE_BODY, AsyncMock())
        second, _ = await _create_link_token(_CREATE_BODY, AsyncMock())

        assert isinstance(first, CreateLinkTokenResponse)
        assert isinstance(second, CreateLinkTokenResponse)
        assert first.token != second.token

    async def test_the_display_fields_are_stored_only_when_the_bot_sent_them(self):
        """An absent display field must stay absent rather than be stored as an empty string."""
        redis_client = AsyncMock()
        body = CreateLinkTokenRequest(
            platform="discord",
            platform_user_id="user123",
            username="alice",
            display_name="Alice",
        )
        response, _ = await _create_link_token(body, redis_client)

        assert redis_client.hset.await_args.kwargs["mapping"] == {
            "platform": "discord",
            "platform_user_id": "user123",
            "username": "alice",
            "display_name": "Alice",
        }
        assert isinstance(response, CreateLinkTokenResponse)
        assert response.token

    async def test_issuing_a_token_stamps_the_wide_event_and_the_audit_trail(self):
        """The audit entry is the only record of which platform account a token was minted for, and must never carry the token itself."""
        redis_client = AsyncMock()
        response, event = await _create_link_token(_CREATE_BODY, redis_client)

        assert event["operation"] == "create_link_token"
        assert event["platform"] == "discord"
        assert event["outcome"] == "success"
        assert event["audit"] == [
            {
                "msg": "platform link token issued",
                "actor": AUDIT_ACTOR_BOT_API,
                "resource": hash_platform_user_id("user123"),
                "provider": "discord",
            }
        ]
        assert isinstance(response, CreateLinkTokenResponse)
        assert response.token not in str(event)

    async def test_a_platform_header_mismatch_is_refused_and_audited(self):
        """An API-key holder must not mint a token for a platform it is not authenticated as; the refusal names the mismatch and nothing is stored."""
        redis_client = AsyncMock()
        refusal, event = await _create_link_token(
            _CREATE_BODY, redis_client, bot_platform="telegram", bot_platform_user_id="user123"
        )

        assert isinstance(refusal, HTTPException)
        assert refusal.status_code == 403
        assert refusal.detail == "Platform in body does not match X-Bot-Platform header"
        assert event["audit"] == [
            {
                "msg": "platform link token rejected",
                "actor": AUDIT_ACTOR_BOT_API,
                "resource": hash_platform_user_id("user123"),
                "provider": "discord",
                "reason": "platform_header_mismatch",
            }
        ]
        redis_client.hset.assert_not_awaited()

    async def test_a_platform_user_id_header_mismatch_is_refused_and_audited(self):
        """The second half of the guard (right platform, someone else's handle) carries its own reason in the audit trail."""
        redis_client = AsyncMock()
        refusal, event = await _create_link_token(
            _CREATE_BODY, redis_client, bot_platform="discord", bot_platform_user_id="SOMEONE_ELSE"
        )

        assert isinstance(refusal, HTTPException)
        assert refusal.status_code == 403
        assert refusal.detail == (
            "platform_user_id in body does not match X-Bot-Platform-User-Id header"
        )
        assert event["audit"] == [
            {
                "msg": "platform link token rejected",
                "actor": AUDIT_ACTOR_BOT_API,
                "resource": hash_platform_user_id("user123"),
                "provider": "discord",
                "reason": "platform_user_id_header_mismatch",
            }
        ]
        redis_client.hset.assert_not_awaited()

    @pytest.mark.parametrize(
        ("missing", "reason"),
        [
            ({"bot_platform": None, "bot_platform_user_id": None}, "platform_header_mismatch"),
            ({"bot_platform": None}, "platform_header_mismatch"),
            ({"bot_platform_user_id": None}, "platform_user_id_header_mismatch"),
        ],
        ids=["neither", "no_platform", "no_user_id"],
    )
    @pytest.mark.regression
    async def test_a_key_that_names_no_account_mints_nothing(
        self, missing: dict[str, None], reason: str
    ) -> None:
        """Regression: leaving the platform headers out skipped the check and minted for anyone."""
        redis_client = AsyncMock()
        refusal, event = await _create_link_token(_CREATE_BODY, redis_client, **missing)

        assert isinstance(refusal, HTTPException)
        assert refusal.status_code == 403
        assert event["audit"] == [
            {
                "msg": "platform link token rejected",
                "actor": AUDIT_ACTOR_BOT_API,
                "resource": hash_platform_user_id("user123"),
                "provider": "discord",
                "reason": reason,
            }
        ]
        redis_client.hset.assert_not_awaited()

    async def test_headers_that_match_the_body_mint_the_token(self):
        """The guard compares for inequality: flipped to ==, matching headers would refuse every mint."""
        redis_client = AsyncMock()
        response, event = await _create_link_token(
            _CREATE_BODY,
            redis_client,
            bot_platform="discord",
            bot_platform_user_id="user123",
        )

        assert isinstance(response, CreateLinkTokenResponse)
        assert response.token
        assert event["outcome"] == "success"
        redis_client.hset.assert_awaited_once()


# ---------------------------------------------------------------------------
# POST /bot/redeem-link-code
# ---------------------------------------------------------------------------

LINKED_USER_ID = "6812f0b3c9a14e2b7d5a91cc"
#: What the bot sends once the person answered; the code stays on the server.
ANSWER_BODY = {"platform": "telegram", "platform_user_id": "TG42"}
OFFER_BODY = {**ANSWER_BODY, "code": "CODE123"}
#: The bot headers naming the account that body is for.
REDEEMER = {"bot_platform": "telegram", "bot_platform_user_id": "TG42"}


async def _as_redeemer(request: Request) -> None:
    """Stand in for the middleware's record of which account the bot acts for."""
    request.state.bot_platform = REDEEMER["bot_platform"]
    request.state.bot_platform_user_id = REDEEMER["bot_platform_user_id"]


#: What a WhatsApp user typed over the prefill before sending it.
OWN_MESSAGE = "actually, can you sort my inbox before monday?"
PREFS = OnboardingPreferences(profession="founder", needs=[OnboardingNeed.INBOX])
BUBBLES = [
    "Hey. I'm with you on Telegram now.",
    "Your inbox is out of control. Every morning I'll have it sorted and the replies drafted.",
    "One tap and that switches on. The link is live for the next hour:",
    "Gmail: https://gaia.test/connect/abc",
]
GET_OFFER_PATCH = "app.api.v1.endpoints.bot_links.get_link_offer"
DROP_OFFER_PATCH = "app.api.v1.endpoints.bot_links.drop_link_offer"
READ_CODE_PATCH = "app.api.v1.endpoints.bot_links.read_platform_link_code"
STORE_OFFER_PATCH = "app.api.v1.endpoints.bot_links.store_link_offer"
PLAN_GATE_PATCH = "app.api.v1.endpoints.bot_links.require_platform_plan"
LINKABLE_PATCH = "app.api.v1.endpoints.bot_links.PlatformLinkService.ensure_linkable"
CLAIM_PATCH = "app.api.v1.endpoints.bot_links.claim_platform_link_code"
DISCARD_PATCH = "app.api.v1.endpoints.bot_links.discard_platform_link_code"
RELEASE_PATCH = "app.api.v1.endpoints.bot_links.release_platform_link_code"
COMPLETE_PATCH = "app.api.v1.endpoints.bot_links.complete_platform_link"
USER_PATCH = "app.api.v1.endpoints.bot_links.get_user_by_id"
CONTACT_PATCH = "app.api.v1.endpoints.bot_links.build_first_contact"
PERSIST_PATCH = "app.api.v1.endpoints.bot_links._persist_first_contact"
# The repository lookup under ``resolve_bot_user``: patched there so the endpoint's
# real document -> AuthenticatedUser build still runs.
LINKED_LOOKUP_PATCH = "app.utils.auth_utils.user_repository.get_by_platform_id"


#: Link completion's own module, patched whole when a test needs the real
#: completion to run (the delivery outcome it reports is what is under test).
COMPLETION_MODULE = "app.services.platform_link_completion"


def _claimed() -> LinkCodeClaim:
    """Build a code this request won the claim on."""
    return LinkCodeClaim(payload=PlatformLinkCodePayload(user_id=LINKED_USER_ID, preferences=PREFS))


def _link_result(is_new_link: bool = True) -> PlatformLinkResult:
    return PlatformLinkResult(
        status="linked",
        platform="telegram",
        platform_user_id="TG42",
        connected_at="2026-09-01T00:00:00Z",
        is_new_link=is_new_link,
    )


def _completion(is_new_link: bool = True, delivered: bool = True) -> PlatformLinkCompletion:
    """Build what the endpoint gets back from link completion."""
    return PlatformLinkCompletion(link=_link_result(is_new_link), first_contact_delivered=delivered)


class TestRedeemLinkCode:
    """POST /api/v1/bot/redeem-link-code."""

    @pytest.fixture(autouse=True)
    def _offer(self):
        """Hold the code this account was asked about and now answers yes to."""
        with patch(
            GET_OFFER_PATCH,
            new_callable=AsyncMock,
            return_value=OfferLinkCodeRequest(**OFFER_BODY),
        ) as mock_offer:
            yield mock_offer

    @pytest.fixture(autouse=True)
    def _drop_offer(self):
        with patch(DROP_OFFER_PATCH, new_callable=AsyncMock, return_value=True) as mock_drop:
            yield mock_drop

    @pytest.fixture(autouse=True)
    def _linked_user(self):
        """Stub the user lookup the greeting reads the linked user's name from.

        Returns a user with no name by default; tests that care about the name override it.
        """
        with patch(USER_PATCH, new_callable=AsyncMock, return_value=None) as mock_get_user:
            yield mock_get_user

    @pytest.fixture(autouse=True)
    def _already_linked(self):
        """Whether the presenting platform account is ALREADY linked.

        Reads the database, so it is stubbed for the whole class and defaults to
        "nobody": a code that is gone and a handle nobody knows is the expired
        link every rejection test means. The idempotency tests override it.
        """
        with patch(LINKED_LOOKUP_PATCH, new_callable=AsyncMock, return_value=None) as mock_linked:
            yield mock_linked

    @pytest.fixture(autouse=True)
    def _first_contact(self):
        """Stub the bundle composer (its own copy is proven in test_first_contact.py); here only that the endpoint returns whatever it composed matters."""
        with (
            patch(CONTACT_PATCH, new_callable=AsyncMock, return_value=BUBBLES) as mock_contact,
            patch(PERSIST_PATCH, new_callable=AsyncMock),
        ):
            yield mock_contact

    async def test_no_api_key(self, client: AsyncClient):
        response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)
        assert response.status_code == 401

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_happy_path_links_and_hands_the_first_contact_to_completion(
        self, _auth: AsyncMock, client: AsyncClient, _offer: AsyncMock
    ):
        _offer.return_value = OfferLinkCodeRequest(
            **OFFER_BODY, username="tg_user", display_name="TG User"
        )
        with (
            patch(
                CLAIM_PATCH,
                new_callable=AsyncMock,
                return_value=_claimed(),
            ),
            patch(DISCARD_PATCH, new_callable=AsyncMock) as mock_discard,
            patch(
                COMPLETE_PATCH, new_callable=AsyncMock, return_value=_completion()
            ) as mock_complete,
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 200
        # Delivered on the outbound queue, so the bot is handed nothing to send.
        assert response.json() == {"linked": True, "delivered": True, "first_contact": []}
        mock_discard.assert_awaited_once_with("CODE123")
        # The code, not the request body, decides which GAIA user gets linked.
        # The composed first contact travels with the link: completion delivers
        # it on the outbound queue, so the bot has nothing to send.
        mock_complete.assert_awaited_once_with(
            LINKED_USER_ID,
            "telegram",
            "TG42",
            profile={"username": "tg_user", "display_name": "TG User"},
            first_contact=BUBBLES,
        )

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    @pytest.mark.parametrize("delivered", [True, False])
    async def test_a_code_from_settings_confirms_the_link_without_a_second_introduction(
        self, _auth: AsyncMock, client: AsyncClient, _first_contact: AsyncMock, delivered: bool
    ):
        """The bot is handed the confirmation when the queue refused it, so nobody links into silence."""
        confirmation = [
            "✅ **You're connected**\n\nYour Telegram account is linked. "
            "Message me anytime, or send `/help` to see what I can do."
        ]
        claim = LinkCodeClaim(
            payload=PlatformLinkCodePayload(user_id=LINKED_USER_ID, preferences=None)
        )
        with (
            patch(CLAIM_PATCH, new_callable=AsyncMock, return_value=claim),
            patch(DISCARD_PATCH, new_callable=AsyncMock) as mock_discard,
            patch(
                COMPLETE_PATCH,
                new_callable=AsyncMock,
                return_value=_completion(delivered=delivered),
            ) as mock_complete,
            patch(PERSIST_PATCH, new_callable=AsyncMock) as mock_persist,
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.json() == {
            "linked": True,
            "delivered": delivered,
            "first_contact": [] if delivered else confirmation,
        }
        assert last_await(mock_complete).kwargs["first_contact"] == confirmation
        _first_contact.assert_not_awaited()
        mock_persist.assert_not_awaited()
        mock_discard.assert_awaited_once_with("CODE123")

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_the_bundle_is_composed_for_the_linked_user_not_the_platform_handle(
        self,
        _auth: AsyncMock,
        client: AsyncClient,
        _linked_user: AsyncMock,
        _first_contact: AsyncMock,
    ):
        """The greeting and connect links are composed off the linked GAIA account, not the platform profile, or they'd greet the wrong person."""
        _linked_user.return_value = UserDocument(
            email="user@example.com", id=LINKED_USER_ID, name="Aryan Randeriya"
        )
        with (
            patch(
                CLAIM_PATCH,
                new_callable=AsyncMock,
                return_value=_claimed(),
            ),
            patch(DISCARD_PATCH, new_callable=AsyncMock),
            patch(COMPLETE_PATCH, new_callable=AsyncMock, return_value=_completion()),
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 200
        _linked_user.assert_awaited_once_with(LINKED_USER_ID)
        _first_contact.assert_awaited_once_with(LINKED_USER_ID, "telegram", "Aryan", PREFS)

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_the_exchange_is_persisted_so_the_next_turn_has_context(
        self, _auth: AsyncMock, client: AsyncClient, _linked_user: AsyncMock
    ):
        """No chat turn ran, so nothing else writes this; without it the user's next message lands in an empty thread."""
        _linked_user.return_value = UserDocument(
            email="user@example.com", id=LINKED_USER_ID, name="Aryan Randeriya"
        )
        with (
            patch(
                CLAIM_PATCH,
                new_callable=AsyncMock,
                return_value=_claimed(),
            ),
            patch(DISCARD_PATCH, new_callable=AsyncMock),
            patch(COMPLETE_PATCH, new_callable=AsyncMock, return_value=_completion()),
            patch(PERSIST_PATCH, new_callable=AsyncMock) as mock_persist,
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 200
        mock_persist.assert_awaited_once_with(
            LINKED_USER_ID, OfferLinkCodeRequest(**OFFER_BODY), BUBBLES
        )

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_a_first_contact_the_queue_refused_comes_back_for_the_bot_to_send(
        self, _auth: AsyncMock, client: AsyncClient
    ):
        """Nothing retries the outbound publish, so a failed first message comes back with delivered=False for the bot to send itself."""
        with (
            patch(
                CLAIM_PATCH,
                new_callable=AsyncMock,
                return_value=_claimed(),
            ),
            patch(DISCARD_PATCH, new_callable=AsyncMock),
            patch(
                f"{COMPLETION_MODULE}.PlatformLinkService.link_account",
                new_callable=AsyncMock,
                return_value=_link_result(),
            ),
            patch(
                f"{COMPLETION_MODULE}.publish_outbound_message",
                new_callable=AsyncMock,
                return_value=OutboundResult.FAILED,
            ),
            patch(f"{COMPLETION_MODULE}.schedule_account_sync", MagicMock()),
            patch(f"{COMPLETION_MODULE}.capture", MagicMock()),
            patch("app.api.v1.endpoints.bot_links.log") as mock_log,
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 200
        assert response.json() == {
            "linked": True,
            "delivered": False,
            "first_contact": BUBBLES,
        }
        # The wide event is how "did the greeting go out" gets answered in
        # Loki; it must carry the real verdict, not a placeholder.
        mock_log.set.assert_any_call(outcome="success", is_new_link=True, delivered=False)

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_a_delivered_first_contact_is_not_handed_back_as_well(
        self, _auth: AsyncMock, client: AsyncClient
    ):
        """Otherwise the bot sends what the outbound queue already sent."""
        with (
            patch(
                CLAIM_PATCH,
                new_callable=AsyncMock,
                return_value=_claimed(),
            ),
            patch(DISCARD_PATCH, new_callable=AsyncMock),
            patch(
                f"{COMPLETION_MODULE}.PlatformLinkService.link_account",
                new_callable=AsyncMock,
                return_value=_link_result(),
            ),
            patch(
                f"{COMPLETION_MODULE}.publish_outbound_message",
                new_callable=AsyncMock,
                return_value=OutboundResult.PUBLISHED,
            ),
            patch(f"{COMPLETION_MODULE}.schedule_account_sync", MagicMock()),
            patch(f"{COMPLETION_MODULE}.capture", MagicMock()),
            patch("app.api.v1.endpoints.bot_links.log") as mock_log,
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 200
        assert response.json() == {"linked": True, "delivered": True, "first_contact": []}
        mock_log.set.assert_any_call(outcome="success", is_new_link=True, delivered=True)

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_the_message_the_user_sent_is_the_one_persisted(
        self, _auth: AsyncMock, client: AsyncClient, _offer: AsyncMock
    ):
        """The WhatsApp prefill is editable, so the text that arrives is theirs."""
        _offer.return_value = OfferLinkCodeRequest(**OFFER_BODY, first_message=OWN_MESSAGE)
        with (
            patch(
                CLAIM_PATCH,
                new_callable=AsyncMock,
                return_value=_claimed(),
            ),
            patch(DISCARD_PATCH, new_callable=AsyncMock),
            patch(COMPLETE_PATCH, new_callable=AsyncMock, return_value=_completion()),
            patch(PERSIST_PATCH, new_callable=AsyncMock) as mock_persist,
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 200
        assert last_await(mock_persist).args[1].first_message == OWN_MESSAGE

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_expired_or_unknown_code_is_rejected_without_linking(
        self, _auth: AsyncMock, client: AsyncClient
    ):
        with (
            patch(CLAIM_PATCH, new_callable=AsyncMock, return_value=LinkCodeClaim()),
            patch(DISCARD_PATCH, new_callable=AsyncMock),
            patch(COMPLETE_PATCH, new_callable=AsyncMock) as mock_complete,
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 400
        assert "expired" in response.json()["message"].lower()
        mock_complete.assert_not_awaited()

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_reused_code_is_rejected_on_the_second_call(
        self, _auth: AsyncMock, client: AsyncClient
    ):
        """Single-use: the store hands the binding over exactly once."""
        claimed = _claimed()
        with (
            patch(CLAIM_PATCH, new_callable=AsyncMock, side_effect=[claimed, LinkCodeClaim()]),
            patch(DISCARD_PATCH, new_callable=AsyncMock),
            patch(COMPLETE_PATCH, new_callable=AsyncMock, return_value=_completion()),
        ):
            first = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)
            second = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert first.status_code == 200
        assert second.status_code == 400

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_a_second_tap_by_the_account_the_code_already_linked_answers_linked(
        self,
        _auth: AsyncMock,
        client: AsyncClient,
        _already_linked: AsyncMock,
        _first_contact: AsyncMock,
    ):
        """A second tap with an already-spent code answers with the same success as the first tap, not an expiry message under a live greeting."""
        with (
            patch(CLAIM_PATCH, new_callable=AsyncMock, return_value=LinkCodeClaim()),
            patch(DISCARD_PATCH, new_callable=AsyncMock) as mock_discard,
            patch(COMPLETE_PATCH, new_callable=AsyncMock) as mock_complete,
            patch(PERSIST_PATCH, new_callable=AsyncMock) as mock_persist,
        ):
            _already_linked.return_value = UserDocument(
                email="user@example.com", id=LINKED_USER_ID, name="Aryan Randeriya"
            )
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 200
        # The first tap's first contact was delivered and is still on screen;
        # the second owes nothing, so the bot is handed nothing to send.
        assert response.json() == {"linked": True, "delivered": True, "first_contact": []}
        _already_linked.assert_awaited_once_with("telegram", "TG42")
        # Every side effect of a first link (outbound first-contact publish,
        # integration_connected capture) hangs off completion.
        mock_complete.assert_not_awaited()
        _first_contact.assert_not_awaited()
        mock_persist.assert_not_awaited()
        mock_discard.assert_not_awaited()

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_a_twin_redemption_still_running_is_answered_like_a_second_tap(
        self,
        _auth: AsyncMock,
        client: AsyncClient,
        _already_linked: AsyncMock,
        _first_contact: AsyncMock,
    ):
        """The same second tap, arriving before the first one finished."""
        with (
            patch(CLAIM_PATCH, new_callable=AsyncMock, return_value=LinkCodeClaim(in_flight=True)),
            patch(DISCARD_PATCH, new_callable=AsyncMock) as mock_discard,
            patch(COMPLETE_PATCH, new_callable=AsyncMock) as mock_complete,
            patch(PERSIST_PATCH, new_callable=AsyncMock) as mock_persist,
        ):
            # The twin has not written the link yet — this is exactly what makes
            # the in-flight case different from a spent code.
            _already_linked.return_value = None
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 200
        assert response.json() == {"linked": True, "delivered": True, "first_contact": []}
        mock_complete.assert_not_awaited()
        _first_contact.assert_not_awaited()
        mock_persist.assert_not_awaited()
        mock_discard.assert_not_awaited()

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_a_refused_redemption_releases_the_code_for_the_retry(
        self, _auth: AsyncMock, client: AsyncClient
    ):
        """The refusal tells the user to tap the same link again, so the code survives it."""
        with (
            patch(CLAIM_PATCH, new_callable=AsyncMock, return_value=_claimed()),
            patch(
                "app.api.v1.endpoints.bot_links.require_platform_plan",
                new_callable=AsyncMock,
                side_effect=AppError(message="needs Pro", status_code=429),
            ),
            patch(DISCARD_PATCH, new_callable=AsyncMock) as mock_discard,
            patch(RELEASE_PATCH, new_callable=AsyncMock) as mock_release,
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 429
        mock_release.assert_awaited_once_with("CODE123")
        mock_discard.assert_not_awaited()

    async def test_a_failure_after_the_link_is_written_spends_the_code_rather_than_releasing_it(
        self,
    ):
        """A post-commit failure spends the code, since a retry would greet the user again; the failure still surfaces."""
        request = MagicMock()
        request.state = _make_request(**REDEEMER)
        broker_down = RuntimeError("could not resolve the outbound destination")
        with (
            patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()),
            patch(CLAIM_PATCH, new_callable=AsyncMock, return_value=_claimed()),
            patch(DISCARD_PATCH, new_callable=AsyncMock) as mock_discard,
            patch(RELEASE_PATCH, new_callable=AsyncMock) as mock_release,
            patch(
                f"{COMPLETION_MODULE}.PlatformLinkService.link_account",
                new_callable=AsyncMock,
                return_value=_link_result(),
            ),
            patch(
                f"{COMPLETION_MODULE}.publish_outbound_message",
                new_callable=AsyncMock,
                side_effect=broker_down,
            ),
            patch(f"{COMPLETION_MODULE}.schedule_account_sync", MagicMock()),
            patch(f"{COMPLETION_MODULE}.capture", MagicMock()),
        ):
            async with log_context("redeem_link_code_test"):
                with pytest.raises(PostLinkSideEffectError) as excinfo:
                    await redeem_link_code(request, LinkOfferAnswerRequest(**ANSWER_BODY))

        assert excinfo.value.__cause__ is broker_down
        mock_discard.assert_awaited_once_with("CODE123")
        mock_release.assert_not_awaited()

    async def test_the_retry_after_that_failure_does_not_greet_the_user_a_second_time(
        self, _already_linked: AsyncMock
    ):
        """The same tap against the link the failed redemption wrote must not send the first contact twice."""
        spent = False

        async def _discard(code: str) -> None:
            nonlocal spent
            spent = True

        async def _claim(code: str) -> LinkCodeClaim:
            return LinkCodeClaim() if spent else _claimed()

        publish = AsyncMock(
            side_effect=[RuntimeError("could not resolve the outbound destination"), None]
        )
        link = AsyncMock(return_value=_link_result())
        request = MagicMock()
        request.state = _make_request(**REDEEMER)
        body = LinkOfferAnswerRequest(**ANSWER_BODY)
        # The link the first redemption wrote before it fell over.
        _already_linked.return_value = UserDocument(
            email="user@example.com", id=LINKED_USER_ID, name="Aryan Randeriya"
        )

        with (
            patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()),
            patch(CLAIM_PATCH, new=_claim),
            patch(DISCARD_PATCH, new=_discard),
            patch(RELEASE_PATCH, new_callable=AsyncMock),
            patch(
                f"{COMPLETION_MODULE}.PlatformLinkService.link_account",
                new=link,
            ),
            patch(f"{COMPLETION_MODULE}.publish_outbound_message", new=publish),
            patch(f"{COMPLETION_MODULE}.schedule_account_sync", MagicMock()),
            patch(f"{COMPLETION_MODULE}.capture", MagicMock()),
        ):
            async with log_context("redeem_link_code_test"):
                with pytest.raises(PostLinkSideEffectError):
                    await redeem_link_code(request, body)
                retry = await redeem_link_code(request, body)

        assert retry.linked is True
        assert retry.first_contact == []
        # One tap, one greeting attempt, one link write.
        assert publish.await_count == 1
        assert link.await_count == 1

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_a_spent_code_presented_by_an_unlinked_account_still_expires(
        self, _auth: AsyncMock, client: AsyncClient, _already_linked: AsyncMock
    ):
        """The idempotent answer is only for the account the code already linked; a spent code replayed from a different handle must stay a dead link."""
        with (
            patch(CLAIM_PATCH, new_callable=AsyncMock, return_value=LinkCodeClaim()),
            patch(COMPLETE_PATCH, new_callable=AsyncMock) as mock_complete,
        ):
            _already_linked.return_value = None
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 400
        assert "expired" in response.json()["message"].lower()
        mock_complete.assert_not_awaited()

    async def test_the_idempotent_answer_is_audited_as_a_link_that_already_held(self):
        """A success that writes nothing still needs its own audit entry and outcome, or a second tap is indistinguishable from a fresh link."""
        body = LinkOfferAnswerRequest(**ANSWER_BODY)
        request = MagicMock()
        request.state = _make_request(**REDEEMER)

        with (
            patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()),
            patch(CLAIM_PATCH, new_callable=AsyncMock, return_value=LinkCodeClaim()),
            patch(
                LINKED_LOOKUP_PATCH,
                new_callable=AsyncMock,
                return_value=UserDocument(email="user@example.com", id=LINKED_USER_ID),
            ),
        ):
            async with log_context("redeem_link_code_test"):
                result = await redeem_link_code(request, body)
                event = dict(log.get())

        assert result.linked is True
        assert event["user"] == {"id": LINKED_USER_ID}
        assert event["outcome"] == "success"
        assert event["is_new_link"] is False
        assert event["audit"] == [
            {
                "msg": "platform link code already redeemed by this account",
                "actor": LINKED_USER_ID,
                "resource": hash_platform_user_id("TG42"),
                "provider": "telegram",
            }
        ]
        assert "CODE123" not in str(event)

    async def test_the_in_flight_answer_is_audited_as_a_redemption_already_running(self):
        """The twin holds the claim, so no user id is known yet -- the bot is the actor."""
        body = LinkOfferAnswerRequest(**ANSWER_BODY)
        request = MagicMock()
        request.state = _make_request(**REDEEMER)

        with (
            patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()),
            patch(
                CLAIM_PATCH,
                new_callable=AsyncMock,
                return_value=LinkCodeClaim(in_flight=True),
            ),
            patch(LINKED_LOOKUP_PATCH, new_callable=AsyncMock, return_value=None),
        ):
            async with log_context("redeem_link_code_test"):
                result = await redeem_link_code(request, body)
                event = dict(log.get())

        assert result.linked is True
        assert event["outcome"] == "success"
        assert event["is_new_link"] is False
        assert event["audit"] == [
            {
                "msg": "platform link code already being redeemed by this account",
                "actor": AUDIT_ACTOR_BOT_API,
                "resource": hash_platform_user_id("TG42"),
                "provider": "telegram",
            }
        ]
        assert "CODE123" not in str(event)

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_account_linked_elsewhere_returns_409(
        self, _auth: AsyncMock, client: AsyncClient
    ):
        with (
            patch(
                CLAIM_PATCH,
                new_callable=AsyncMock,
                return_value=_claimed(),
            ),
            patch(DISCARD_PATCH, new_callable=AsyncMock) as mock_discard,
            patch(RELEASE_PATCH, new_callable=AsyncMock) as mock_release,
            patch(
                COMPLETE_PATCH,
                new_callable=AsyncMock,
                side_effect=AppError(
                    message="This telegram account is already linked to another GAIA user",
                    status_code=409,
                ),
            ),
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 409
        # The refusal asks the user to unlink and tap again: the code must still
        # work, and nothing was written for it to have been spent on.
        mock_discard.assert_not_awaited()
        mock_release.assert_awaited_once_with("CODE123")
        assert "already linked" in response.json()["message"]

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_invalid_platform_is_rejected(self, _auth: AsyncMock, client: AsyncClient):
        response = await client.post(
            f"{BOT_BASE}/redeem-link-code", json={**ANSWER_BODY, "platform": "myspace"}
        )
        assert response.status_code == 422
        # The rejection names the offending platform — a bot operator sending a
        # typo'd platform has to be able to tell what was wrong from the body.
        errors = response.json()["errors"]
        assert [err["loc"] for err in errors] == [["body", "platform"]]
        assert "myspace" in errors[0]["msg"]

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_header_mismatch_is_rejected_before_the_code_is_consumed(
        self, _auth: AsyncMock, client: AsyncClient
    ):
        """An API-key holder must not redeem a code onto someone else's handle."""

        async def _mismatched_request(request):
            request.state.bot_platform = "telegram"
            request.state.bot_platform_user_id = "SOMEONE_ELSE"

        with (
            patch(
                "app.api.v1.endpoints.bot_links.require_bot_api_key",
                new=AsyncMock(side_effect=_mismatched_request),
            ),
            patch(CLAIM_PATCH, new_callable=AsyncMock) as mock_claim,
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 403
        mock_claim.assert_not_awaited()

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_a_platform_mismatch_alone_is_enough_to_reject(
        self, _auth: AsyncMock, client: AsyncClient
    ):
        """The two halves of the guard are independent: a Discord key redeeming a Telegram code still carries the same handle it is authenticated for."""

        async def _wrong_platform(request):
            request.state.bot_platform = "discord"
            request.state.bot_platform_user_id = "TG42"

        with (
            patch(
                "app.api.v1.endpoints.bot_links.require_bot_api_key",
                new=AsyncMock(side_effect=_wrong_platform),
            ),
            patch(CLAIM_PATCH, new_callable=AsyncMock) as mock_claim,
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 403
        mock_claim.assert_not_awaited()

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_the_expired_code_body_tells_the_user_what_to_do_next(
        self, _auth: AsyncMock, client: AsyncClient
    ):
        """The body is the whole reply a bot user sees for a stale link; the why/fix pair turns a dead end into a retry."""
        with (
            patch(CLAIM_PATCH, new_callable=AsyncMock, return_value=LinkCodeClaim()),
            patch(DISCARD_PATCH, new_callable=AsyncMock),
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 400
        assert response.json() == {
            "message": "This link has expired or was already used.",
            "why": "the one-tap code is single-use and short-lived",
            "fix": "head back to GAIA on the web and pick your platform again",
        }

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_the_header_mismatch_body_names_the_mismatch(
        self, _auth: AsyncMock, client: AsyncClient
    ):
        async def _mismatched_request(request):
            request.state.bot_platform = "telegram"
            request.state.bot_platform_user_id = "SOMEONE_ELSE"

        with patch(
            "app.api.v1.endpoints.bot_links.require_bot_api_key",
            new=AsyncMock(side_effect=_mismatched_request),
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 403
        assert response.json() == {
            "message": "Request body does not match the authenticated bot headers"
        }

    async def test_a_matching_header_is_not_treated_as_a_mismatch(self, client: AsyncClient):
        """The guard compares for inequality: flipped to ==, matching headers would 403 every redemption."""

        with (
            patch(
                "app.api.v1.endpoints.bot_links.require_bot_api_key",
                new=AsyncMock(side_effect=_as_redeemer),
            ),
            patch(
                CLAIM_PATCH,
                new_callable=AsyncMock,
                return_value=_claimed(),
            ),
            patch(DISCARD_PATCH, new_callable=AsyncMock),
            patch(COMPLETE_PATCH, new_callable=AsyncMock, return_value=_completion()),
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 200

    async def test_the_presented_code_is_the_one_redeemed_and_the_plan_is_checked(
        self, client: AsyncClient
    ):
        """Losing either the code or the plan check would link the wrong person, or check nobody's plan."""
        with (
            patch(
                "app.api.v1.endpoints.bot_links.require_bot_api_key",
                new=AsyncMock(side_effect=_as_redeemer),
            ),
            patch(
                CLAIM_PATCH,
                new_callable=AsyncMock,
                return_value=_claimed(),
            ) as mock_claim,
            patch(DISCARD_PATCH, new_callable=AsyncMock) as mock_discard,
            patch(
                "app.api.v1.endpoints.bot_links.require_platform_plan", new_callable=AsyncMock
            ) as mock_plan,
            patch(COMPLETE_PATCH, new_callable=AsyncMock, return_value=_completion()),
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 200
        mock_claim.assert_awaited_once_with("CODE123")
        mock_plan.assert_awaited_once_with(LINKED_USER_ID, "telegram")
        # Spent exactly once, and only after the link was written.
        mock_discard.assert_awaited_once_with("CODE123")

    @patch(
        "app.api.v1.endpoints.bot_links.require_bot_api_key",
        new_callable=AsyncMock,
        side_effect=_as_redeemer,
    )
    async def test_a_plan_wall_leaves_the_code_live_for_the_retry(
        self, _auth: AsyncMock, client: AsyncClient
    ):
        """A lapsed user who subscribes and taps again must not be told the link expired: the wall refuses without spending the code."""
        with (
            patch(
                CLAIM_PATCH,
                new_callable=AsyncMock,
                return_value=_claimed(),
            ),
            patch(DISCARD_PATCH, new_callable=AsyncMock) as mock_discard,
            patch(
                "app.api.v1.endpoints.bot_links.require_platform_plan",
                new=AsyncMock(
                    side_effect=AppError(message="Subscription required", status_code=402)
                ),
            ),
            patch(COMPLETE_PATCH, new_callable=AsyncMock) as mock_complete,
        ):
            response = await client.post(f"{BOT_BASE}/redeem-link-code", json=ANSWER_BODY)

        assert response.status_code == 402
        mock_complete.assert_not_awaited()
        mock_discard.assert_not_awaited()

    async def test_a_spend_that_fails_after_a_successful_link_still_answers_linked(self):
        """The link and its greeting already happened; a Redis blip at spend time is logged, not a 500."""
        request = MagicMock()
        request.state = _make_request(**REDEEMER)
        with (
            patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()),
            patch(CLAIM_PATCH, new_callable=AsyncMock, return_value=_claimed()),
            patch(DISCARD_PATCH, new_callable=AsyncMock, side_effect=RedisError("down")),
            patch(RELEASE_PATCH, new_callable=AsyncMock) as mock_release,
            patch("app.api.v1.endpoints.bot_links.require_platform_plan", new=AsyncMock()),
            patch(COMPLETE_PATCH, new_callable=AsyncMock, return_value=_completion()),
            patch("app.api.v1.endpoints.bot_links.log") as mock_log,
        ):
            result = await redeem_link_code(request, LinkOfferAnswerRequest(**ANSWER_BODY))

        assert result.linked is True
        assert result.delivered is True
        mock_release.assert_not_awaited()
        mock_log.error.assert_called_once_with(
            "platform link code could not be spent after the link was written",
            error_type="RedisError",
            error="down",
            replay_window_seconds=PLATFORM_LINK_CODE_TTL,
        )

    async def test_a_successful_redemption_stamps_the_wide_event_and_the_audit_trail(self):
        """The audit entry is the only record of which GAIA user claimed which handle; the wide event makes the redemption findable at all."""
        body = LinkOfferAnswerRequest(**ANSWER_BODY)
        request = MagicMock()
        request.state = _make_request(**REDEEMER)

        with (
            patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()),
            patch(
                CLAIM_PATCH,
                new_callable=AsyncMock,
                return_value=_claimed(),
            ),
            patch(DISCARD_PATCH, new_callable=AsyncMock),
            patch("app.api.v1.endpoints.bot_links.require_platform_plan", new=AsyncMock()),
            patch(COMPLETE_PATCH, new_callable=AsyncMock, return_value=_completion()),
        ):
            async with log_context("redeem_link_code_test"):
                result = await redeem_link_code(request, body)
                event = dict(log.get())

        assert result.linked is True
        assert event["operation"] == "redeem_link_code"
        assert event["platform"] == "telegram"
        assert event["user"] == {"id": LINKED_USER_ID}
        assert event["outcome"] == "success"
        assert event["is_new_link"] is True
        assert event["audit"] == [
            {
                "msg": "platform account linked via one-tap code",
                "actor": LINKED_USER_ID,
                "resource": hash_platform_user_id("TG42"),
                "provider": "telegram",
            }
        ]

    async def test_a_rejected_code_is_audited_with_its_reason_and_never_the_code(self):
        """A probe hammering codes must be findable in the audit entry, which never carries the code being guessed."""
        body = LinkOfferAnswerRequest(**ANSWER_BODY)
        request = MagicMock()
        request.state = _make_request(**REDEEMER)

        with (
            patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()),
            patch(CLAIM_PATCH, new_callable=AsyncMock, return_value=LinkCodeClaim()),
            patch(DISCARD_PATCH, new_callable=AsyncMock),
        ):
            async with log_context("redeem_link_code_test"):
                with pytest.raises(AppError) as exc_info:
                    await redeem_link_code(request, body)
                event = dict(log.get())

        assert exc_info.value.status_code == 400
        assert event["audit"] == [
            {
                "msg": "platform link code rejected",
                "actor": AUDIT_ACTOR_BOT_API,
                "resource": hash_platform_user_id("TG42"),
                "provider": "telegram",
                "reason": "unknown_or_expired_code",
            }
        ]
        assert "CODE123" not in str(event)

    @pytest.mark.parametrize(
        "missing",
        [
            {"bot_platform": None, "bot_platform_user_id": None},
            {"bot_platform": None},
            {"bot_platform_user_id": None},
        ],
        ids=["neither", "no_platform", "no_user_id"],
    )
    @pytest.mark.regression
    async def test_a_key_that_names_no_account_redeems_nothing(
        self, missing: dict[str, None]
    ) -> None:
        """Regression: leaving the platform headers out let the key redeem a code for anyone."""
        request = MagicMock()
        request.state = _make_request(**(REDEEMER | missing))
        with (
            patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()),
            patch(
                "app.api.v1.endpoints.bot_links.claim_platform_link_code", new_callable=AsyncMock
            ) as claim,
            pytest.raises(AppError) as refused,
        ):
            await redeem_link_code(request, LinkOfferAnswerRequest(**ANSWER_BODY))

        assert refused.value.status_code == 403
        claim.assert_not_awaited()

    async def test_a_header_mismatch_is_audited_as_a_mismatch_not_a_bad_code(self):
        """Two rejections share one audit message, so reason alone separates an expired link from an API key reaching for someone else's handle."""
        body = LinkOfferAnswerRequest(**ANSWER_BODY)
        request = MagicMock()
        request.state = _make_request(bot_platform="telegram", bot_platform_user_id="SOMEONE_ELSE")

        with patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()):
            async with log_context("redeem_link_code_test"):
                with pytest.raises(AppError) as exc_info:
                    await redeem_link_code(request, body)
                event = dict(log.get())

        assert exc_info.value.status_code == 403
        assert exc_info.value.message == "Request body does not match the authenticated bot headers"
        assert event["operation"] == "redeem_link_code"
        assert event["platform"] == "telegram"
        assert event["audit"] == [
            {
                "msg": "platform link code rejected",
                "actor": AUDIT_ACTOR_BOT_API,
                "resource": hash_platform_user_id("TG42"),
                "provider": "telegram",
                "reason": "platform_header_mismatch",
            }
        ]

    async def test_a_yes_with_no_question_waiting_links_nothing(self, _offer: AsyncMock):
        """A plain yes in an ordinary chat answers 404, which the bot reads as a normal message."""
        _offer.return_value = None
        request = MagicMock()
        request.state = _make_request(**REDEEMER)
        with (
            patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()),
            patch(CLAIM_PATCH, new_callable=AsyncMock) as mock_claim,
            pytest.raises(AppError) as refused,
        ):
            await redeem_link_code(request, LinkOfferAnswerRequest(**ANSWER_BODY))

        assert refused.value.status_code == 404
        assert refused.value.message == "No link is waiting for an answer."
        assert refused.value.why == "this account was not asked to link, or the question lapsed"
        assert refused.value.fix == "tap the link again"
        _offer.assert_awaited_once_with("telegram", "TG42")
        mock_claim.assert_not_awaited()

    async def test_a_link_answers_the_question_so_it_is_dropped(self, _drop_offer: AsyncMock):
        request = MagicMock()
        request.state = _make_request(**REDEEMER)
        with (
            patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()),
            patch(CLAIM_PATCH, new_callable=AsyncMock, return_value=_claimed()),
            patch(DISCARD_PATCH, new_callable=AsyncMock),
            patch(COMPLETE_PATCH, new_callable=AsyncMock, return_value=_completion()),
        ):
            await redeem_link_code(request, LinkOfferAnswerRequest(**ANSWER_BODY))

        _drop_offer.assert_awaited_once_with("telegram", "TG42")

    async def test_a_refused_link_keeps_the_question_so_another_yes_can_retry(
        self, _drop_offer: AsyncMock
    ):
        request = MagicMock()
        request.state = _make_request(**REDEEMER)
        with (
            patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()),
            patch(CLAIM_PATCH, new_callable=AsyncMock, return_value=_claimed()),
            patch(
                PLAN_GATE_PATCH, new=AsyncMock(side_effect=AppError(message="Pro", status_code=402))
            ),
            patch(RELEASE_PATCH, new_callable=AsyncMock),
            pytest.raises(AppError),
        ):
            await redeem_link_code(request, LinkOfferAnswerRequest(**ANSWER_BODY))

        _drop_offer.assert_not_awaited()


class TestOfferLinkCode:
    """POST /api/v1/bot/offer-link-code: names the account a code links, and links nothing."""

    @pytest.fixture(autouse=True)
    def _nothing_links(self):
        """Check that no offer claims, spends or completes, whatever its outcome."""
        with (
            patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()),
            patch(CLAIM_PATCH, new_callable=AsyncMock) as claim,
            patch(COMPLETE_PATCH, new_callable=AsyncMock) as complete,
        ):
            yield
        claim.assert_not_awaited()
        complete.assert_not_awaited()

    @pytest.fixture(autouse=True)
    def _already_linked(self):
        with patch(LINKED_LOOKUP_PATCH, new_callable=AsyncMock, return_value=None) as linked:
            yield linked

    @pytest.fixture(autouse=True)
    def _code(self):
        payload = PlatformLinkCodePayload(user_id=LINKED_USER_ID, preferences=PREFS)
        with patch(READ_CODE_PATCH, new_callable=AsyncMock, return_value=payload) as read:
            yield read

    @pytest.fixture(autouse=True)
    def _owner(self):
        owner = UserDocument(email="dhruv@example.com", id=LINKED_USER_ID)
        with patch(USER_PATCH, new_callable=AsyncMock, return_value=owner) as get_user:
            yield get_user

    @pytest.fixture(autouse=True)
    def _plan(self):
        with patch(PLAN_GATE_PATCH, new_callable=AsyncMock) as plan:
            yield plan

    @pytest.fixture(autouse=True)
    def _linkable(self):
        with patch(LINKABLE_PATCH, new_callable=AsyncMock) as linkable:
            yield linkable

    @pytest.fixture(autouse=True)
    def _store(self):
        with patch(STORE_OFFER_PATCH, new_callable=AsyncMock) as store:
            yield store

    @staticmethod
    def _request(**state: object) -> MagicMock:
        request = MagicMock()
        request.state = _make_request(**(REDEEMER | state))
        return request

    async def test_the_account_is_named_masked_and_the_code_is_held(
        self,
        _code: AsyncMock,
        _owner: AsyncMock,
        _plan: AsyncMock,
        _linkable: AsyncMock,
        _store: AsyncMock,
        _already_linked: AsyncMock,
    ):
        body = OfferLinkCodeRequest(**OFFER_BODY, first_message=OWN_MESSAGE)
        async with log_context("offer_link_code_test"):
            result = await offer_link_code(self._request(), body)
            event = dict(log.get())

        assert result.account_email == "dh***@example.com"
        _already_linked.assert_awaited_once_with("telegram", "TG42")
        _code.assert_awaited_once_with("CODE123")
        _owner.assert_awaited_once_with(LINKED_USER_ID)
        _plan.assert_awaited_once_with(LINKED_USER_ID, "telegram")
        _linkable.assert_awaited_once_with(LINKED_USER_ID, "telegram", "TG42")
        _store.assert_awaited_once_with(body)
        assert event["operation"] == "offer_link_code"
        assert event["platform"] == "telegram"
        assert event["user"] == {"id": LINKED_USER_ID}
        assert event["outcome"] == "success"
        assert event["already_linked"] is False
        assert "CODE123" not in str(event)

    async def test_an_account_already_linked_is_asked_nothing(
        self, _already_linked: AsyncMock, _code: AsyncMock, _store: AsyncMock
    ):
        _already_linked.return_value = UserDocument(email="user@example.com", id=LINKED_USER_ID)
        async with log_context("offer_link_code_test"):
            result = await offer_link_code(self._request(), OfferLinkCodeRequest(**OFFER_BODY))
            event = dict(log.get())

        assert result.account_email is None
        assert event["user"] == {"id": LINKED_USER_ID}
        assert event["outcome"] == "success"
        assert event["already_linked"] is True
        _code.assert_not_awaited()
        _store.assert_not_awaited()

    @pytest.mark.parametrize("gone", ["code", "owner"])
    async def test_a_code_that_names_no_account_is_a_dead_link(
        self, gone: str, _code: AsyncMock, _owner: AsyncMock, _store: AsyncMock
    ):
        """An unknown code and a deleted owner's code both read as an expired link."""
        (_code if gone == "code" else _owner).return_value = None
        async with log_context("offer_link_code_test"):
            with pytest.raises(AppError) as refused:
                await offer_link_code(self._request(), OfferLinkCodeRequest(**OFFER_BODY))
            event = dict(log.get())

        assert refused.value.status_code == 400
        assert refused.value.message == "This link has expired or was already used."
        assert event["audit"] == [
            {
                "msg": "platform link code rejected",
                "actor": AUDIT_ACTOR_BOT_API,
                "resource": hash_platform_user_id("TG42"),
                "provider": "telegram",
                "reason": "unknown_or_expired_code",
            }
        ]
        _store.assert_not_awaited()

    async def test_a_plan_wall_is_met_before_the_question(
        self, _plan: AsyncMock, _store: AsyncMock
    ):
        _plan.side_effect = AppError(message="needs Pro", status_code=429)
        with pytest.raises(AppError) as refused:
            await offer_link_code(self._request(), OfferLinkCodeRequest(**OFFER_BODY))

        assert refused.value.status_code == 429
        _store.assert_not_awaited()

    @pytest.mark.parametrize(
        ("conflict", "code"),
        [
            (PlatformAccountTakenError("telegram"), "platform_account_taken"),
            (AccountHasDifferentPlatformError("telegram"), "account_has_other_platform_account"),
        ],
        ids=["taken", "other_account"],
    )
    async def test_a_link_that_would_conflict_is_refused_before_the_question(
        self, conflict: Exception, code: str, _linkable: AsyncMock, _store: AsyncMock
    ):
        _linkable.side_effect = conflict
        with pytest.raises(AppError) as refused:
            await offer_link_code(self._request(), OfferLinkCodeRequest(**OFFER_BODY))

        assert (refused.value.status_code, refused.value.code) == (409, code)
        assert refused.value.message == str(conflict)
        assert refused.value.__cause__ is conflict
        _store.assert_not_awaited()

    async def test_a_header_mismatch_learns_nothing_about_the_code(
        self, _code: AsyncMock, _store: AsyncMock
    ):
        with pytest.raises(AppError) as refused:
            await offer_link_code(
                self._request(bot_platform_user_id="SOMEONE_ELSE"),
                OfferLinkCodeRequest(**OFFER_BODY),
            )

        assert refused.value.status_code == 403
        _code.assert_not_awaited()
        _store.assert_not_awaited()


class TestDeclineLinkCode:
    """POST /api/v1/bot/decline-link-code."""

    @pytest.mark.parametrize("waiting", [True, False])
    async def test_a_no_drops_the_question_and_says_whether_one_was_waiting(self, waiting: bool):
        request = MagicMock()
        request.state = _make_request(**REDEEMER)
        with (
            patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()),
            patch(DROP_OFFER_PATCH, new_callable=AsyncMock, return_value=waiting) as mock_drop,
        ):
            async with log_context("decline_link_code_test"):
                result = await decline_link_code(request, LinkOfferAnswerRequest(**ANSWER_BODY))
                event = dict(log.get())

        assert result.declined is waiting
        mock_drop.assert_awaited_once_with("telegram", "TG42")
        assert event["operation"] == "decline_link_code"
        assert event["platform"] == "telegram"
        assert event["outcome"] == "success"
        assert event["declined"] is waiting

    async def test_a_header_mismatch_drops_nothing(self):
        request = MagicMock()
        request.state = _make_request(bot_platform="telegram", bot_platform_user_id="SOMEONE_ELSE")
        with (
            patch("app.api.v1.endpoints.bot_links.require_bot_api_key", new=AsyncMock()),
            patch(DROP_OFFER_PATCH, new_callable=AsyncMock) as mock_drop,
            pytest.raises(AppError) as refused,
        ):
            await decline_link_code(request, LinkOfferAnswerRequest(**ANSWER_BODY))

        assert refused.value.status_code == 403
        mock_drop.assert_not_awaited()

    @pytest.mark.parametrize(("route", "body"), [("offer", OFFER_BODY), ("decline", ANSWER_BODY)])
    async def test_no_api_key_is_refused(
        self, client: AsyncClient, route: str, body: dict[str, str]
    ):
        response = await client.post(f"{BOT_BASE}/{route}-link-code", json=body)
        assert response.status_code == 401


# ---------------------------------------------------------------------------
# GET /bot/link-token-info/{token}
# ---------------------------------------------------------------------------


SESSION_PATCH = "app.api.v1.endpoints.bot_links.BotService.get_or_create_session"
LOG_PATCH = "app.api.v1.endpoints.bot_links.log"


@pytest.fixture
def runtime() -> Runtime:
    runtime = Runtime()
    install_runtime_ports(runtime.ports)
    return runtime


async def _logged(runtime: Runtime) -> list[Entry]:
    return [logged.entry for logged in await runtime.log.read_after("conv-1", LINKED_USER_ID, 0)]


class TestPersistFirstContact:
    """The redeem endpoint logs the first contact as the bot thread's opening entries."""

    async def test_logs_the_opener_as_first_contact_then_the_introduction(self, runtime: Runtime):
        """The opener logged is the user's actual editable message, flagged so it wakes no reply."""
        body = OfferLinkCodeRequest(**OFFER_BODY, first_message=OWN_MESSAGE)
        with patch(SESSION_PATCH, new_callable=AsyncMock, return_value="conv-1") as session:
            await _persist_first_contact(LINKED_USER_ID, body, BUBBLES)

        actor = AuthenticatedUser(user_id=LINKED_USER_ID)
        session.assert_awaited_once_with("telegram", "TG42", None, actor, is_dm=True)
        opener, intro = await _logged(runtime)
        assert isinstance(opener, UserMessage)
        assert (opener.text, opener.first_contact) == (OWN_MESSAGE, True)
        assert isinstance(intro, Notice)
        assert intro.text == NEW_MESSAGE_BREAKER.join(BUBBLES)
        state = await runtime.log.state("conv-1", LINKED_USER_ID)
        assert state.unsettled_waking == ()

    async def test_a_link_that_carried_no_message_logs_no_user_message(self, runtime: Runtime):
        """A Telegram deep link is a tap, not a sentence; no message the user never sent is logged."""
        with patch(SESSION_PATCH, new_callable=AsyncMock, return_value="conv-1"):
            await _persist_first_contact(
                LINKED_USER_ID, OfferLinkCodeRequest(**OFFER_BODY), BUBBLES
            )

        (intro,) = await _logged(runtime)
        assert isinstance(intro, Notice)
        assert intro.text == NEW_MESSAGE_BREAKER.join(BUBBLES)

    async def test_a_failed_write_is_logged_and_never_raised(self, runtime: Runtime):
        """The link already succeeded and the code is spent; a transcript failure must not turn that into an unretryable error."""
        with (
            patch(SESSION_PATCH, new_callable=AsyncMock, side_effect=RuntimeError("database down")),
            patch(LOG_PATCH) as mock_log,
        ):
            await _persist_first_contact(
                LINKED_USER_ID, OfferLinkCodeRequest(**OFFER_BODY), BUBBLES
            )
        assert await _logged(runtime) == []
        # error, not warning: nothing retries this, so the thread is permanently
        # missing the introduction GAIA already sent.
        mock_log.error.assert_called_once_with(
            "could not persist the first-contact exchange",
            user={"id": LINKED_USER_ID},
            provider=OFFER_BODY["platform"],
            error="database down",
            error_type="RuntimeError",
        )
        mock_log.warning.assert_not_called()


class TestGetLinkTokenInfo:
    """GET /api/v1/bot/link-token-info/{token}."""

    @patch("app.api.v1.endpoints.bot_links.redis_cache")
    async def test_link_token_info_success(
        self,
        mock_redis: MagicMock,
        client: AsyncClient,
    ):
        mock_redis.client.hgetall = AsyncMock(
            return_value={
                "platform": "discord",
                "username": "alice",
                "display_name": "Alice",
            }
        )
        response = await client.get(f"{BOT_BASE}/link-token-info/sometoken")
        assert response.status_code == 200
        data = response.json()
        assert data["platform"] == "discord"
        assert data["username"] == "alice"

    @patch("app.api.v1.endpoints.bot_links.redis_cache")
    async def test_link_token_info_not_found(
        self,
        mock_redis: MagicMock,
        client: AsyncClient,
    ):
        mock_redis.client.hgetall = AsyncMock(return_value={})
        response = await client.get(f"{BOT_BASE}/link-token-info/badtoken")
        assert response.status_code == 404

    @patch("app.api.v1.endpoints.bot_links.redis_cache")
    async def test_the_record_is_read_under_the_token_key_and_only_display_fields_returned(
        self, mock_redis: MagicMock, client: AsyncClient
    ):
        """The unauthenticated route must return only what the confirmation page shows, never the platform user id."""
        mock_redis.client.hgetall = AsyncMock(
            return_value={
                "platform": "discord",
                "platform_user_id": "user123",
                "username": "alice",
                "display_name": "Alice",
            }
        )
        response = await client.get(f"{BOT_BASE}/link-token-info/sometoken")

        assert response.status_code == 200
        assert response.json() == {
            "platform": "discord",
            "username": "alice",
            "display_name": "Alice",
        }
        mock_redis.client.hgetall.assert_awaited_once_with(
            f"{PLATFORM_LINK_TOKEN_PREFIX}:sometoken"
        )

    async def test_a_presented_token_stamps_the_wide_event_and_the_audit_trail(self):
        with patch("app.api.v1.endpoints.bot_links.redis_cache") as mock_redis:
            mock_redis.client.hgetall = AsyncMock(
                return_value={"platform": "discord", "username": "alice"}
            )
            async with log_context("link_token_info_test"):
                result = await get_link_token_info("sometoken")
                event = dict(log.get())

        assert result.platform == "discord"
        assert event["operation"] == "get_link_token_info"
        assert event["platform"] == "discord"
        assert event["outcome"] == "success"
        assert event["audit"] == [
            {
                "msg": "platform link token presented",
                "actor": AUDIT_ACTOR_UNAUTHENTICATED,
                "provider": "discord",
            }
        ]

    async def test_a_lookup_miss_is_audited_as_a_probe_and_never_carries_the_token(self):
        """The audit entry for a lookup miss records the probe and reason, never the token being guessed."""
        with patch("app.api.v1.endpoints.bot_links.redis_cache") as mock_redis:
            mock_redis.client.hgetall = AsyncMock(return_value={})
            async with log_context("link_token_info_test"):
                with pytest.raises(HTTPException) as exc_info:
                    await get_link_token_info("GUESSED_TOKEN")
                event = dict(log.get())

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "Token not found or expired"
        assert event["audit"] == [
            {
                "msg": "platform link token lookup rejected",
                "actor": AUDIT_ACTOR_UNAUTHENTICATED,
                "reason": "unknown_or_expired_token",
            }
        ]
        assert "GUESSED_TOKEN" not in str(event)
