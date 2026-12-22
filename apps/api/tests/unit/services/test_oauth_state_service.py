"""Unit tests for OAuth state management service."""

from unittest.mock import AsyncMock, PropertyMock, patch

import pytest

from app.constants.cache import STATE_KEY_PREFIX, STATE_TOKEN_TTL
from app.constants.log_tags import LogTag
from app.models.oauth_models import OAuthStateData
from app.services.oauth.oauth_state_service import (
    attach_connected_account,
    create_oauth_state,
    is_safe_redirect_path,
    validate_and_consume_oauth_state,
)
from tests.helpers import unchecked

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_redis_client():
    """Mock the redis_cache.client property used by the state service."""
    mock_client = AsyncMock()
    mock_client.hset = AsyncMock()
    mock_client.expire = AsyncMock()
    mock_client.hgetall = AsyncMock(return_value={})
    mock_client.delete = AsyncMock()
    with patch("app.services.oauth.oauth_state_service.redis_cache") as mock_cache:
        type(mock_cache).client = PropertyMock(return_value=mock_client)
        yield mock_client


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


class TestValidateAndConsumeOAuthState:
    async def test_valid_token_returns_state_data(self, mock_redis_client):
        mock_redis_client.hgetall = AsyncMock(
            return_value={
                "user_id": "user123",
                "redirect_path": "/settings",
                "integration_id": "gmail",
            }
        )

        result = await validate_and_consume_oauth_state("valid_token_abc")

        assert result is not None
        assert result["user_id"] == "user123"
        assert result["redirect_path"] == "/settings"
        assert result["integration_id"] == "gmail"

    async def test_valid_token_is_deleted_after_consumption(self, mock_redis_client):
        mock_redis_client.hgetall = AsyncMock(
            return_value={
                "user_id": "user123",
                "redirect_path": "/c",
                "integration_id": "gmail",
            }
        )

        await validate_and_consume_oauth_state("valid_token_abc")

        expected_key = f"{STATE_KEY_PREFIX}:valid_token_abc"
        mock_redis_client.delete.assert_awaited_once_with(expected_key)

    async def test_expired_token_returns_none(self, mock_redis_client):
        """Expired/missing tokens return empty dict from hgetall."""
        mock_redis_client.hgetall = AsyncMock(return_value={})

        result = await validate_and_consume_oauth_state("expired_token")

        assert result is None
        # Should NOT try to delete a non-existent token
        mock_redis_client.delete.assert_not_awaited()

    async def test_invalid_token_returns_none(self, mock_redis_client):
        mock_redis_client.hgetall = AsyncMock(return_value={})

        result = await validate_and_consume_oauth_state("nonexistent_token")

        assert result is None

    async def test_incomplete_state_data_missing_user_id_returns_none(self, mock_redis_client):
        """The warning tells a malformed state apart from an expired one."""
        mock_redis_client.hgetall = AsyncMock(
            return_value={
                "user_id": "",
                "redirect_path": "/c",
                "integration_id": "gmail",
            }
        )

        with patch("app.services.oauth.oauth_state_service.log") as mock_log:
            result = await validate_and_consume_oauth_state("token_abc")

        assert result is None
        mock_log.warning.assert_called_once_with(
            f"{LogTag.OAUTH} Incomplete OAuth state data for token"
        )

    async def test_incomplete_state_data_missing_redirect_path_returns_none(
        self, mock_redis_client
    ):
        mock_redis_client.hgetall = AsyncMock(
            return_value={
                "user_id": "user123",
                "redirect_path": "",
                "integration_id": "gmail",
            }
        )

        result = await validate_and_consume_oauth_state("token_abc")

        assert result is None

    async def test_incomplete_state_data_missing_integration_id_returns_none(
        self, mock_redis_client
    ):
        mock_redis_client.hgetall = AsyncMock(
            return_value={
                "user_id": "user123",
                "redirect_path": "/c",
                "integration_id": "",
            }
        )

        result = await validate_and_consume_oauth_state("token_abc")

        assert result is None

    async def test_all_fields_missing_returns_none(self, mock_redis_client):
        """Hgetall returns data with empty-string defaults for missing keys."""
        mock_redis_client.hgetall = AsyncMock(
            return_value={
                "user_id": "",
                "redirect_path": "",
                "integration_id": "",
            }
        )

        result = await validate_and_consume_oauth_state("token_abc")

        assert result is None

    async def test_redis_exception_returns_none(self, mock_redis_client):
        """Any Redis error should be caught and return None."""
        mock_redis_client.hgetall = AsyncMock(side_effect=Exception("Redis connection lost"))

        result = await validate_and_consume_oauth_state("token_abc")

        assert result is None

    async def test_redis_error_on_delete_still_returns_data(self, mock_redis_client):
        """A delete failure after a good hgetall is caught by the outer try/except, so validate still returns None."""
        mock_redis_client.hgetall = AsyncMock(
            return_value={
                "user_id": "user123",
                "redirect_path": "/c",
                "integration_id": "gmail",
            }
        )
        mock_redis_client.delete = AsyncMock(side_effect=Exception("Redis delete error"))

        result = await validate_and_consume_oauth_state("token_abc")

        # The exception is caught by the outer try/except, returns None
        assert result is None

    async def test_correct_redis_key_format(self, mock_redis_client):
        """Verify the correct Redis key format is used."""
        mock_redis_client.hgetall = AsyncMock(
            return_value={
                "user_id": "user123",
                "redirect_path": "/c",
                "integration_id": "notion",
            }
        )

        await validate_and_consume_oauth_state("my_state_token_xyz")

        expected_key = f"{STATE_KEY_PREFIX}:my_state_token_xyz"
        mock_redis_client.hgetall.assert_awaited_once_with(expected_key)

    async def test_state_data_defaults_for_missing_keys(self, mock_redis_client):
        """If hgetall returns a dict without some keys, they default to ''."""
        mock_redis_client.hgetall = AsyncMock(
            return_value={
                "user_id": "user123",
                # redirect_path and integration_id are missing from Redis
            }
        )

        result = await validate_and_consume_oauth_state("token_abc")

        # Both redirect_path and integration_id would be empty -> validation fails
        assert result is None

    async def test_replay_attack_prevention(self, mock_redis_client):
        """Token is deleted after first successful validation (one-time use)."""
        state_data = {
            "user_id": "user123",
            "redirect_path": "/c",
            "integration_id": "gmail",
        }

        # First call: token exists
        mock_redis_client.hgetall = AsyncMock(return_value=state_data)
        result1 = await validate_and_consume_oauth_state("one_time_token")
        assert result1 is not None

        # Token deleted
        mock_redis_client.delete.assert_awaited_once()

        # Second call: token gone
        mock_redis_client.hgetall = AsyncMock(return_value={})
        result2 = await validate_and_consume_oauth_state("one_time_token")
        assert result2 is None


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
        )

    async def test_is_empty_when_none_was_attached(self, fake_redis) -> None:
        token = await create_oauth_state("user123", "/integrations", "gmail")

        result = await validate_and_consume_oauth_state(token)

        assert result == OAuthStateData(
            user_id="user123",
            redirect_path="/integrations",
            integration_id="gmail",
            connected_account_id="",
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
