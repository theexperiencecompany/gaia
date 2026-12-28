"""Unit tests for OAuth state management service."""

import asyncio
import hashlib
from typing import cast
from unittest.mock import AsyncMock, PropertyMock, patch

import fakeredis
import pytest

from app.constants.auth import MOBILE_CONNECT_RETURN_PATH
from app.constants.cache import STATE_KEY_PREFIX, STATE_TOKEN_TTL
from app.constants.integrations import ConnectEntry
from app.constants.log_tags import LogTag
from app.db.redis import AsyncRedisCommands
from app.models.oauth_models import ConnectStart, OAuthStateData
from app.services.oauth.oauth_state_service import (
    attach_connected_account,
    connect_return_url,
    create_oauth_state,
    is_safe_redirect_path,
    validate_and_consume_oauth_state,
)
from tests.helpers import overlapping, unchecked

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_redis_client():
    """Mock the redis_cache.client property used by the state service."""
    mock_client = AsyncMock()
    mock_client.hset = AsyncMock()
    mock_client.expire = AsyncMock()
    with patch("app.services.oauth.oauth_state_service.redis_cache") as mock_cache:
        type(mock_cache).client = PropertyMock(return_value=mock_client)
        yield mock_client


class TestConnectReturnUrl:
    def test_a_phone_sign_in_returns_to_the_app(self) -> None:
        assert (
            connect_return_url("https://web.example", MOBILE_CONNECT_RETURN_PATH)
            == "gaiamobile://integrations/connected"
        )

    @pytest.mark.parametrize("path", ["/integrations", f"{MOBILE_CONNECT_RETURN_PATH}/x"])
    def test_any_other_path_stays_on_the_web(self, path: str) -> None:
        assert connect_return_url("https://web.example", path) == f"https://web.example{path}"

    def test_merges_callback_params_and_drops_stale_connect_trigger(self) -> None:
        url = connect_return_url(
            "http://localhost:3410",
            "/integrations?connect=posthog&tab=analytics",
            {"id": "posthog", "status": "connected", "name": "PostHog Cloud"},
        )
        assert url == (
            "http://localhost:3410/integrations"
            "?tab=analytics&id=posthog&status=connected&name=PostHog%20Cloud"
        )

    def test_merges_callback_params_without_double_question_mark_on_marketplace_return(
        self,
    ) -> None:
        url = connect_return_url(
            "http://localhost:3410",
            "/integrations?id=posthog&refresh=true",
            {"id": "posthog", "status": "connected", "name": "PostHog"},
        )
        assert url == (
            "http://localhost:3410/integrations"
            "?refresh=true&id=posthog&status=connected&name=PostHog"
        )


# ---------------------------------------------------------------------------
# is_safe_redirect_path (synchronous, no mocks needed)
# ---------------------------------------------------------------------------


class TestIsSafeRedirectPath:
    def test_valid_simple_path(self):
        assert is_safe_redirect_path("/c") is True

    def test_valid_nested_path(self):
        assert is_safe_redirect_path("/settings/integrations") is True

    def test_valid_path_with_query_params(self):
        assert is_safe_redirect_path("/c?tab=chat") is True

    def test_control_characters_return_false(self):
        assert is_safe_redirect_path("/bad\x00path") is False
        assert is_safe_redirect_path("/bad\x1fpath") is False
        assert is_safe_redirect_path("/bad\x7fpath") is False

    def test_ordinary_space_is_not_a_control_character(self):
        assert is_safe_redirect_path("/ok path") is True

    def test_empty_string_returns_false(self):
        assert is_safe_redirect_path("") is False

    def test_none_returns_false(self):
        # Although type-hinted as str, the code handles falsy values
        assert is_safe_redirect_path(unchecked(None)) is False

    def test_relative_path_without_slash_returns_false(self):
        assert is_safe_redirect_path("settings") is False

    def test_absolute_url_with_http_returns_false(self):
        assert is_safe_redirect_path("/redirect?url=http://evil.com") is False

    def test_absolute_url_with_https_returns_false(self):
        assert is_safe_redirect_path("/redirect?url=https://evil.com") is False

    def test_protocol_relative_url_returns_false(self):
        assert is_safe_redirect_path("//evil.com") is False

    def test_double_slash_in_path_returns_false(self):
        assert is_safe_redirect_path("/foo//bar") is False

    def test_javascript_scheme_returns_false(self):
        assert is_safe_redirect_path("/test?x=javascript:alert(1)") is False

    def test_javascript_scheme_uppercase_returns_false(self):
        assert is_safe_redirect_path("/test?x=JAVASCRIPT:alert(1)") is False

    def test_javascript_scheme_mixed_case_returns_false(self):
        assert is_safe_redirect_path("/test?x=JaVaScRiPt:alert(1)") is False

    def test_data_scheme_returns_false(self):
        assert is_safe_redirect_path("/test?x=data:text/html,<h1>hi</h1>") is False

    def test_vbscript_scheme_returns_false(self):
        assert is_safe_redirect_path("/test?x=vbscript:msgbox") is False

    def test_file_scheme_returns_false(self):
        assert is_safe_redirect_path("/test?x=file:///etc/passwd") is False

    def test_ftp_scheme_returns_false(self):
        assert is_safe_redirect_path("/test?x=ftp://evil.com") is False

    def test_ftps_scheme_returns_false(self):
        assert is_safe_redirect_path("/test?x=ftps://evil.com") is False

    def test_ws_scheme_returns_false(self):
        assert is_safe_redirect_path("/test?x=ws://evil.com") is False

    def test_wss_scheme_returns_false(self):
        assert is_safe_redirect_path("/test?x=wss://evil.com") is False

    def test_path_traversal_returns_false(self):
        assert is_safe_redirect_path("/../../etc/passwd") is False

    def test_path_traversal_middle_returns_false(self):
        assert is_safe_redirect_path("/foo/../bar") is False

    def test_at_sign_returns_false(self):
        assert is_safe_redirect_path("/user@evil.com") is False

    def test_at_sign_in_query_returns_false(self):
        assert is_safe_redirect_path("/foo?email=user@evil.com") is False

    def test_valid_path_with_hash_fragment(self):
        assert is_safe_redirect_path("/c#section") is True

    def test_valid_path_with_numeric_segment(self):
        assert is_safe_redirect_path("/c/12345") is True

    def test_single_slash_is_valid(self):
        assert is_safe_redirect_path("/") is True


# ---------------------------------------------------------------------------
# create_oauth_state
# ---------------------------------------------------------------------------


class TestCreateOAuthState:
    async def test_creates_state_with_valid_params(self, mock_redis_client):
        token = await create_oauth_state(
            user_id="user123",
            redirect_path="/settings/integrations",
            integration_id="gmail",
        )

        assert isinstance(token, str)
        assert len(token) > 0

        # Verify Redis hset was called with correct key prefix and data
        mock_redis_client.hset.assert_awaited_once()
        call_kwargs = mock_redis_client.hset.call_args
        state_key = call_kwargs[0][0] if call_kwargs[0] else call_kwargs.kwargs.get("name")
        assert state_key.startswith(f"{STATE_KEY_PREFIX}:")

        mapping = call_kwargs.kwargs.get("mapping") or call_kwargs[1].get("mapping")
        assert mapping["user_id"] == "user123"
        assert mapping["redirect_path"] == "/settings/integrations"
        assert mapping["integration_id"] == "gmail"

    async def test_sets_correct_ttl(self, mock_redis_client):
        token = await create_oauth_state(
            user_id="user123",
            redirect_path="/c",
            integration_id="notion",
        )

        mock_redis_client.expire.assert_awaited_once()
        call_args = mock_redis_client.expire.call_args
        state_key = call_args[0][0]
        ttl = call_args[0][1]
        assert ttl == STATE_TOKEN_TTL
        assert state_key == f"{STATE_KEY_PREFIX}:{token}"

    async def test_generates_unique_tokens(self, mock_redis_client):
        token1 = await create_oauth_state("user1", "/c", "gmail")
        token2 = await create_oauth_state("user2", "/c", "gmail")

        assert token1 != token2

    async def test_unsafe_redirect_path_defaults_to_safe_path(self, mock_redis_client):
        """Unsafe redirect paths should be replaced with '/c'."""
        token = await create_oauth_state(
            user_id="user123",
            redirect_path="https://evil.com",
            integration_id="gmail",
        )

        assert isinstance(token, str)
        call_kwargs = mock_redis_client.hset.call_args
        mapping = call_kwargs.kwargs.get("mapping") or call_kwargs[1].get("mapping")
        assert mapping["redirect_path"] == "/c"

    async def test_protocol_relative_redirect_defaults_to_safe_path(self, mock_redis_client):
        await create_oauth_state(
            user_id="user123",
            redirect_path="//evil.com/steal",
            integration_id="gmail",
        )

        call_kwargs = mock_redis_client.hset.call_args
        mapping = call_kwargs.kwargs.get("mapping") or call_kwargs[1].get("mapping")
        assert mapping["redirect_path"] == "/c"

    async def test_path_traversal_redirect_defaults_to_safe_path(self, mock_redis_client):
        await create_oauth_state(
            user_id="user123",
            redirect_path="/../../etc/passwd",
            integration_id="gmail",
        )

        call_kwargs = mock_redis_client.hset.call_args
        mapping = call_kwargs.kwargs.get("mapping") or call_kwargs[1].get("mapping")
        assert mapping["redirect_path"] == "/c"

    async def test_empty_redirect_path_defaults_to_safe_path(self, mock_redis_client):
        await create_oauth_state(
            user_id="user123",
            redirect_path="",
            integration_id="gmail",
        )

        call_kwargs = mock_redis_client.hset.call_args
        mapping = call_kwargs.kwargs.get("mapping") or call_kwargs[1].get("mapping")
        assert mapping["redirect_path"] == "/c"

    async def test_javascript_redirect_defaults_to_safe_path(self, mock_redis_client):
        await create_oauth_state(
            user_id="user123",
            redirect_path="/x?r=javascript:alert(1)",
            integration_id="gmail",
        )

        call_kwargs = mock_redis_client.hset.call_args
        mapping = call_kwargs.kwargs.get("mapping") or call_kwargs[1].get("mapping")
        assert mapping["redirect_path"] == "/c"


# ---------------------------------------------------------------------------
# validate_and_consume_oauth_state
# ---------------------------------------------------------------------------


async def _stored_state(redis: fakeredis.aioredis.FakeRedis, **fields: str) -> str:
    """Store a state hash with exactly these fields and return its token."""
    await cast(AsyncRedisCommands, redis).hset(f"{STATE_KEY_PREFIX}:stored_token", mapping=fields)
    return "stored_token"


class TestValidateAndConsumeOAuthState:
    async def test_a_valid_token_returns_its_state_and_is_gone(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        token = await _stored_state(
            fake_redis, user_id="user123", redirect_path="/settings", integration_id="gmail"
        )

        result = await validate_and_consume_oauth_state(token)

        assert result == OAuthStateData(
            user_id="user123",
            redirect_path="/settings",
            integration_id="gmail",
            connected_account_id="",
            started_from="",
            browser_proof="",
            replaces_account_id="",
        )
        assert await fake_redis.keys("*") == []

    async def test_how_it_was_started_comes_back_with_only_a_digest_of_the_cookie(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        start = ConnectStart(
            entry=ConnectEntry.LINK, browser_nonce="opened", replaces_account_id="acct_1"
        )
        token = await create_oauth_state("user123", "/c", "gmail", start)

        result = await validate_and_consume_oauth_state(token)

        assert result is not None
        assert (result["started_from"], result["replaces_account_id"]) == ("link", "acct_1")
        assert result["browser_proof"] == hashlib.sha256(b"opened").hexdigest()

    async def test_consuming_one_token_leaves_the_others(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        first = await create_oauth_state("user123", "/c", "gmail")
        second = await create_oauth_state("user123", "/c", "notion")

        await validate_and_consume_oauth_state(first)

        assert await fake_redis.keys("*") == [f"{STATE_KEY_PREFIX}:{second}"]

    async def test_a_used_token_is_refused(self, fake_redis: fakeredis.aioredis.FakeRedis) -> None:
        token = await create_oauth_state("user123", "/c", "gmail")

        assert await validate_and_consume_oauth_state(token) is not None
        assert await validate_and_consume_oauth_state(token) is None

    @pytest.mark.regression
    async def test_two_callbacks_racing_on_one_token_admit_one(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        token = await create_oauth_state("user123", "/c", "gmail")

        # A state read on its own, before its delete, would be seen by both callbacks.
        with patch.object(
            fake_redis, "hgetall", overlapping(cast(AsyncRedisCommands, fake_redis).hgetall)
        ):
            results = await asyncio.gather(
                validate_and_consume_oauth_state(token), validate_and_consume_oauth_state(token)
            )

        assert sum(result is not None for result in results) == 1

    async def test_an_unknown_token_returns_none(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        assert await validate_and_consume_oauth_state("nonexistent_token") is None

    @pytest.mark.parametrize("missing", ["user_id", "redirect_path", "integration_id"])
    @pytest.mark.parametrize("blank", [True, False], ids=["blank", "absent"])
    async def test_incomplete_state_is_refused_and_told_apart_from_an_expired_one(
        self, fake_redis: fakeredis.aioredis.FakeRedis, missing: str, blank: bool
    ) -> None:
        fields = {"user_id": "user123", "redirect_path": "/c", "integration_id": "gmail"}
        del fields[missing]
        if blank:
            fields[missing] = ""
        token = await _stored_state(fake_redis, **fields)

        with patch("app.services.oauth.oauth_state_service.log") as mock_log:
            result = await validate_and_consume_oauth_state(token)

        assert result is None
        mock_log.warning.assert_called_once_with(
            f"{LogTag.OAUTH} Incomplete OAuth state data for token"
        )

    async def test_a_redis_failure_admits_nobody(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        token = await create_oauth_state("user123", "/c", "gmail")

        with patch.object(fake_redis, "pipeline", side_effect=ConnectionError("Redis is down")):
            assert await validate_and_consume_oauth_state(token) is None


class TestTheAccountAttachedAtInitiate:
    async def test_comes_back_with_the_consumed_state(self, fake_redis) -> None:
        token = await create_oauth_state("user123", "/integrations", "gmail")
        await attach_connected_account(token, "ca_1")

        result = await validate_and_consume_oauth_state(token)

        assert result == OAuthStateData(
            user_id="user123",
            redirect_path="/integrations",
            integration_id="gmail",
            connected_account_id="ca_1",
            started_from="",
            browser_proof="",
            replaces_account_id="",
        )

    async def test_is_empty_when_none_was_attached(self, fake_redis) -> None:
        token = await create_oauth_state("user123", "/integrations", "gmail")

        result = await validate_and_consume_oauth_state(token)

        assert result == OAuthStateData(
            user_id="user123",
            redirect_path="/integrations",
            integration_id="gmail",
            connected_account_id="",
            started_from="",
            browser_proof="",
            replaces_account_id="",
        )


class TestSafeRedirectPathControlCharacters:
    """Control characters can be normalized into protocol-relative paths by browsers."""

    @pytest.mark.parametrize(
        "path",
        [
            "/\t/evil.com",
            "/\n/evil.com",
            "/\r/evil.com",
            "/\x00/evil.com",
            "/c\x1f",
            "/c\x7f",
        ],
    )
    def test_control_characters_are_rejected(self, path: str) -> None:
        assert is_safe_redirect_path(path) is False
