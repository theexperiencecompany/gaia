"""OAuth Integration Connection Lifecycle.

Integration tests for the OAuth connection lifecycle — URL generation,
callback handling, status tracking, token management, disconnect cleanup,
reconnection, multi-provider isolation, and integration resolution — against
the real oauth/integration services (oauth_state_service,
integration_connection_service, user_integration_status, user_integrations,
integration_resolver, oauth_config, oauth_service, integration_pause).

Mocked: Redis, MongoDB collections, the Composio service, and the MCP client.
"""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from app.config.oauth_config import (
    OAUTH_INTEGRATIONS,
    get_integration_by_id,
)
from app.constants.integrations import (
    MAX_ACCOUNTS_PER_INTEGRATION,
    AccountConnectOutcome,
    IntegrationStatus,
)
from app.db.repositories.scouts import scouts_repository
from app.db.repositories.signal_memory import signal_memory_repository
from app.db.repositories.user_integrations import ConnectTransition
from app.models.integration_models import (
    Integration,
    IntegrationAccount,
    UserIntegrationDocument,
)
from app.models.mcp_config import MCPConfig
from app.models.oauth_models import OAuthIntegration
from app.models.scheduler_models import DeactivationReason
from app.services.integrations.integration_account_lifecycle import (
    AccountConnected,
    AccountLimitReached,
    record_connected_account,
    remove_account,
    update_account,
)
from app.services.integrations.integration_connection_service import (
    build_integrations_config,
    connect_composio_integration,
    connect_mcp_integration,
    disconnect_integration,
)
from app.services.integrations.integration_expiry import expire_account
from app.services.integrations.integration_resolver import (
    IntegrationResolver,
    ResolvedIntegration,
)
from app.services.integrations.user_integration_status import (
    update_user_integration_status,
)
from app.services.integrations.user_integrations import remove_user_integration
from app.services.oauth.oauth_state_service import (
    create_oauth_state,
    is_safe_redirect_path,
    validate_and_consume_oauth_state,
)
from app.services.workflow.integration_pause import (
    resume_workflows_for_reconnected_integration,
)
from app.utils.errors import AppError
from tests.integration_account_factories import with_nickname

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

USER_ID = "507f1f77bcf86cd799439011"
USER_ID_2 = "507f1f77bcf86cd799439022"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_mock_redis() -> AsyncMock:
    """Create a mock Redis client that stores state in a dict."""
    store: dict[str, dict[str, str]] = {}
    ttls: dict[str, int] = {}

    redis = AsyncMock()

    async def _hset(key: str, mapping: dict[str, str]) -> None:
        store[key] = dict(mapping)

    async def _hgetall(key: str) -> dict[str, str]:
        return store.get(key, {})

    async def _expire(key: str, ttl: int) -> None:
        ttls[key] = ttl

    async def _delete(key: str) -> None:
        store.pop(key, None)
        ttls.pop(key, None)

    redis.hset = AsyncMock(side_effect=_hset)
    redis.hgetall = AsyncMock(side_effect=_hgetall)
    redis.expire = AsyncMock(side_effect=_expire)
    redis.delete = AsyncMock(side_effect=_delete)
    redis._store = store
    redis._ttls = ttls

    return redis


def _matches_guard(account: IntegrationAccount, guard: Mapping[str, object]) -> bool:
    """Evaluate a transition guard: a field equals a value, or differs from it under $ne."""
    for field, expected in guard.items():
        actual = getattr(account, field)
        if isinstance(expected, dict) and "$ne" in expected:
            if actual == expected["$ne"]:
                return False
        elif actual != expected:
            return False
    return True


class _FakeUserIntegrationRepo:
    """In-memory stand-in for user_integration_repository.

    Preserves the upsert/delete semantics the service layer relies on — one
    record per (user_id, integration_id), connected_at stamped on the
    connected transition and expired_at/expired_reason on the expired one
    (cleared again on reconnect) — so the lifecycle/idempotence/isolation
    assertions hold at the repository seam. The repository's Mongo+Redis
    behaviour itself is covered by
    tests/contracts/test_user_integrations_repository.py.
    """

    def __init__(self) -> None:
        self.docs: dict[tuple[str, str], UserIntegrationDocument] = {}

    async def set_status(
        self,
        user_id: str,
        integration_id: str,
        *,
        status: IntegrationStatus,
        expired_reason: str | None = None,
    ) -> bool:
        key = (user_id, integration_id)
        existing = self.docs.get(key)
        now = datetime.now(UTC)
        fields: dict[str, Any] = {
            "user_id": user_id,
            "integration_id": integration_id,
            "status": status,
            "created_at": existing.created_at if existing else now,
        }
        if existing is not None:
            fields["accounts"] = existing.accounts
            fields["primary_account_id"] = existing.primary_account_id
        if existing is not None and existing.connected_at is not None:
            fields["connected_at"] = existing.connected_at
        if existing is not None and status != "connected":
            fields["expired_at"] = existing.expired_at
            fields["expired_reason"] = existing.expired_reason
        if status == "connected":
            fields["connected_at"] = now
            fields["expired_at"] = None
            fields["expired_reason"] = None
        elif status == "expired":
            fields["expired_at"] = now
            fields["expired_reason"] = expired_reason
        self.docs[key] = UserIntegrationDocument.model_validate(fields)
        return True

    async def mark_connected(self, user_id: str, integration_id: str) -> ConnectTransition:
        existing = self.docs.get((user_id, integration_id))
        if existing is not None and existing.status == IntegrationStatus.CONNECTED:
            return ConnectTransition(
                newly_connected=False, reconnected=existing.connected_at is not None
            )
        await self.set_status(user_id, integration_id, status=IntegrationStatus.CONNECTED)
        return ConnectTransition(
            newly_connected=True,
            reconnected=existing is not None and existing.connected_at is not None,
        )

    async def save_accounts(
        self,
        user_id: str,
        integration_id: str,
        *,
        accounts: list[IntegrationAccount],
        primary_account_id: str | None,
        status: IntegrationStatus,
        expired_reason: str | None = None,
    ) -> UserIntegrationDocument:
        existing = self.docs.get((user_id, integration_id))
        base = existing or UserIntegrationDocument(user_id=user_id, integration_id=integration_id)
        now = datetime.now(UTC)
        stamps: dict[str, Any] = {}
        if status == IntegrationStatus.CONNECTED:
            stamps = {"connected_at": now, "expired_at": None, "expired_reason": None}
        elif status == IntegrationStatus.EXPIRED:
            stamps = {"expired_at": now, "expired_reason": expired_reason}
        doc = base.model_copy(
            update={
                "accounts": list(accounts),
                "primary_account_id": primary_account_id,
                "status": status,
                **stamps,
            }
        )
        self.docs[(user_id, integration_id)] = doc
        return doc

    async def append_account_if_absent(
        self, user_id: str, integration_id: str, account: IntegrationAccount
    ) -> UserIntegrationDocument:
        key = (user_id, integration_id)
        existing = self.docs.get(key) or UserIntegrationDocument(
            user_id=user_id, integration_id=integration_id
        )
        if existing.find_provider_account(account.connected_account_id) is not None:
            self.docs[key] = existing
            return existing
        doc = existing.model_copy(
            update={
                "accounts": [*existing.accounts, account],
                "primary_account_id": existing.primary_account_id or account.id,
                "status": account.status,
                "connected_at": datetime.now(UTC),
                "expired_at": None,
                "expired_reason": None,
            }
        )
        self.docs[key] = doc
        return doc

    async def transition_account(
        self,
        user_id: str,
        integration_id: str,
        account_id: str,
        *,
        guard: Mapping[str, object],
        updates: Mapping[str, object],
    ) -> UserIntegrationDocument | None:
        doc = self.docs.get((user_id, integration_id))
        account = doc.find_account(account_id) if doc else None
        if doc is None or account is None or not _matches_guard(account, guard):
            return None
        updated = doc.model_copy(
            update={
                "accounts": [
                    a.model_copy(update=dict(updates)) if a.id == account_id else a
                    for a in doc.accounts
                ],
                "status": IntegrationStatus.CONNECTED,
                "connected_at": datetime.now(UTC),
                "expired_at": None,
                "expired_reason": None,
            }
        )
        self.docs[(user_id, integration_id)] = updated
        return updated

    async def set_account_nickname(
        self, user_id: str, integration_id: str, account_id: str, nickname: str | None
    ) -> UserIntegrationDocument | None:
        doc = with_nickname(self.docs.get((user_id, integration_id)), account_id, nickname)
        if doc is not None:
            self.docs[(user_id, integration_id)] = doc
        return doc

    async def get_for_user(
        self, user_id: str, integration_id: str
    ) -> UserIntegrationDocument | None:
        return self.docs.get((user_id, integration_id))

    async def delete_for_user(self, user_id: str, integration_id: str) -> bool:
        return self.docs.pop((user_id, integration_id), None) is not None

    @property
    def stored(self) -> list[UserIntegrationDocument]:
        return list(self.docs.values())


@contextmanager
def _patched_repo(repo: _FakeUserIntegrationRepo):
    """Install repo behind both service modules that reach the singleton."""
    with (
        patch(
            "app.services.integrations.user_integration_status.user_integration_repository",
            repo,
        ),
        patch(
            "app.services.integrations.user_integrations.user_integration_repository",
            repo,
        ),
        patch(
            "app.services.integrations.integration_accounts.user_integration_repository",
            repo,
        ),
    ):
        yield


# ---------------------------------------------------------------------------
# Tests — OAuth State Management
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestOAuthStateCreationAndValidation:
    """OAuth state token creation, validation, and consumption."""

    async def test_create_state_returns_token(self) -> None:
        """create_oauth_state returns a non-empty string token."""
        mock_redis = _make_mock_redis()

        with patch("app.services.oauth.oauth_state_service.redis_cache") as mock_cache:
            mock_cache.client = mock_redis

            token = await create_oauth_state(
                user_id=USER_ID,
                redirect_path="/integrations",
                integration_id="gmail",
            )

            assert isinstance(token, str)
            assert len(token) > 0

    async def test_create_state_stores_in_redis_with_ttl(self) -> None:
        """State is stored in Redis with user_id, redirect_path, integration_id, and TTL."""
        mock_redis = _make_mock_redis()

        with patch("app.services.oauth.oauth_state_service.redis_cache") as mock_cache:
            mock_cache.client = mock_redis

            token = await create_oauth_state(
                user_id=USER_ID,
                redirect_path="/c",
                integration_id="slack",
            )

            # Verify data was stored
            state_key = f"oauth_state:{token}"
            stored = mock_redis._store.get(state_key, {})
            assert stored["user_id"] == USER_ID
            assert stored["redirect_path"] == "/c"
            assert stored["integration_id"] == "slack"

            # Verify TTL was set
            assert state_key in mock_redis._ttls

    async def test_validate_and_consume_returns_state_data(self) -> None:
        """validate_and_consume_oauth_state returns stored data and deletes the token."""
        mock_redis = _make_mock_redis()

        with patch("app.services.oauth.oauth_state_service.redis_cache") as mock_cache:
            mock_cache.client = mock_redis

            token = await create_oauth_state(
                user_id=USER_ID,
                redirect_path="/integrations",
                integration_id="gmail",
            )

            result = await validate_and_consume_oauth_state(token)

            assert result is not None
            assert result["user_id"] == USER_ID
            assert result["redirect_path"] == "/integrations"
            assert result["integration_id"] == "gmail"

    async def test_validate_consumes_token_preventing_replay(self) -> None:
        """After validation, the same token cannot be used again (replay prevention)."""
        mock_redis = _make_mock_redis()

        with patch("app.services.oauth.oauth_state_service.redis_cache") as mock_cache:
            mock_cache.client = mock_redis

            token = await create_oauth_state(
                user_id=USER_ID,
                redirect_path="/c",
                integration_id="gmail",
            )

            # First validation succeeds
            first_result = await validate_and_consume_oauth_state(token)
            assert first_result is not None

            # Second validation fails (token consumed)
            second_result = await validate_and_consume_oauth_state(token)
            assert second_result is None

    async def test_validate_invalid_token_returns_none(self) -> None:
        """An unknown/invalid token returns None."""
        mock_redis = _make_mock_redis()

        with patch("app.services.oauth.oauth_state_service.redis_cache") as mock_cache:
            mock_cache.client = mock_redis

            result = await validate_and_consume_oauth_state("nonexistent_token_abc123")
            assert result is None

    async def test_validate_incomplete_state_returns_none(self) -> None:
        """State with missing fields returns None."""
        mock_redis = _make_mock_redis()
        # Manually insert incomplete state
        mock_redis._store["oauth_state:bad_token"] = {
            "user_id": USER_ID,
            "redirect_path": "",
            "integration_id": "",
        }

        with patch("app.services.oauth.oauth_state_service.redis_cache") as mock_cache:
            mock_cache.client = mock_redis

            result = await validate_and_consume_oauth_state("bad_token")
            assert result is None

    async def test_redis_error_returns_none(self) -> None:
        """Redis errors during validation are caught and return None."""
        mock_redis = AsyncMock()
        mock_redis.hgetall = AsyncMock(side_effect=Exception("Redis connection lost"))

        with patch("app.services.oauth.oauth_state_service.redis_cache") as mock_cache:
            mock_cache.client = mock_redis

            result = await validate_and_consume_oauth_state("any_token")
            assert result is None


# ---------------------------------------------------------------------------
# Tests — Redirect Path Safety
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestRedirectPathSafety:
    """Validates the is_safe_redirect_path helper used during state creation."""

    def test_valid_paths(self) -> None:
        assert is_safe_redirect_path("/c") is True
        assert is_safe_redirect_path("/integrations") is True
        assert is_safe_redirect_path("/settings/integrations") is True

    def test_rejects_empty_path(self) -> None:
        assert is_safe_redirect_path("") is False

    def test_rejects_non_slash_start(self) -> None:
        assert is_safe_redirect_path("integrations") is False
        assert is_safe_redirect_path("https://evil.com") is False

    def test_rejects_protocol_relative(self) -> None:
        assert is_safe_redirect_path("//evil.com/callback") is False

    def test_rejects_javascript_protocol(self) -> None:
        assert is_safe_redirect_path("/javascript:alert(1)") is False

    def test_rejects_path_traversal(self) -> None:
        assert is_safe_redirect_path("/../etc/passwd") is False

    def test_rejects_at_sign(self) -> None:
        assert is_safe_redirect_path("/redirect@evil.com") is False

    async def test_unsafe_redirect_defaults_to_safe_path(self) -> None:
        """create_oauth_state replaces unsafe redirect_path with /c."""
        mock_redis = _make_mock_redis()

        with patch("app.services.oauth.oauth_state_service.redis_cache") as mock_cache:
            mock_cache.client = mock_redis

            token = await create_oauth_state(
                user_id=USER_ID,
                redirect_path="https://evil.com",
                integration_id="gmail",
            )

            state_key = f"oauth_state:{token}"
            stored = mock_redis._store.get(state_key, {})
            assert stored["redirect_path"] == "/c"


# ---------------------------------------------------------------------------
# Tests — User Integration Status Tracking
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.usefixtures("fake_redis")
class TestUserIntegrationStatusTracking:
    """Status upsert logic in update_user_integration_status."""

    async def test_create_new_integration_status(self) -> None:
        """Upsert creates a new record when none exists."""
        repo = _FakeUserIntegrationRepo()

        with _patched_repo(repo):
            result = await update_user_integration_status(
                USER_ID, "gmail", IntegrationStatus.CREATED
            )

        assert result is True
        assert len(repo.stored) == 1
        doc = repo.stored[0]
        assert doc.user_id == USER_ID
        assert doc.integration_id == "gmail"
        assert doc.status == "created"

    async def test_update_existing_status_to_connected(self) -> None:
        """Upsert updates an existing record from 'created' to 'connected'."""
        repo = _FakeUserIntegrationRepo()
        repo.docs[(USER_ID, "gmail")] = UserIntegrationDocument.model_validate(
            {
                "user_id": USER_ID,
                "integration_id": "gmail",
                "status": "created",
                "created_at": datetime.now(UTC),
            }
        )

        with _patched_repo(repo):
            result = await update_user_integration_status(
                USER_ID, "gmail", IntegrationStatus.CONNECTED
            )

        assert result is True
        assert len(repo.stored) == 1
        doc = repo.stored[0]
        assert doc.status == "connected"
        assert doc.connected_at is not None

    async def test_callback_for_a_never_added_integration_creates_it_connected(self) -> None:
        """A callback can be the first write for an integration — nothing pre-creates it."""
        repo = _FakeUserIntegrationRepo()

        with _patched_repo(repo):
            result = await update_user_integration_status(
                USER_ID, "gmail", IntegrationStatus.CONNECTED
            )

        assert result is True
        assert len(repo.stored) == 1
        doc = repo.stored[0]
        assert doc.status == "connected"
        assert doc.connected_at is not None
        assert doc.expired_at is None
        assert doc.expired_reason is None

    async def test_upsert_is_idempotent(self) -> None:
        """Calling upsert twice with same status does not create duplicates."""
        repo = _FakeUserIntegrationRepo()

        with _patched_repo(repo):
            await update_user_integration_status(USER_ID, "gmail", IntegrationStatus.CREATED)
            await update_user_integration_status(USER_ID, "gmail", IntegrationStatus.CREATED)

        matching = [d for d in repo.stored if d.user_id == USER_ID and d.integration_id == "gmail"]
        assert len(matching) == 1


# ---------------------------------------------------------------------------
# Tests — Composio Integration Connection
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestComposioIntegrationConnection:
    """connect_composio_integration: OAuth URL generation via Composio."""

    async def test_connect_composio_returns_redirect(self) -> None:
        """Composio connect produces a redirect response with OAuth URL."""

        mock_composio = AsyncMock()
        mock_composio.connect_account = AsyncMock(
            return_value={
                "status": "pending",
                "redirect_url": "https://accounts.google.com/o/oauth2/auth?client_id=xxx",
                "connection_id": "ca_initiated",
            }
        )

        with (
            patch(
                "app.services.integrations.integration_connection_service.get_composio_service",
                return_value=mock_composio,
            ),
            patch(
                "app.services.integrations.integration_connection_service.create_oauth_state",
                AsyncMock(return_value="test_state_token"),
            ),
            patch(
                "app.services.integrations.integration_connection_service.update_user_integration_status",
                AsyncMock(return_value=True),
            ),
            patch(
                "app.services.integrations.integration_connection_service.attach_connected_account",
                AsyncMock(),
            ),
            patch(
                "app.services.integrations.integration_connection_service.get_account_record",
                AsyncMock(return_value=None),
            ),
        ):
            response = await connect_composio_integration(
                user_id=USER_ID,
                integration_id="gmail",
                integration_name="Gmail",
                provider="gmail",
                redirect_path="/integrations",
            )

            assert response.status == "redirect"
            assert response.integration_id == "gmail"
            assert response.redirect_url is not None
            assert "accounts.google.com" in response.redirect_url

    async def test_connect_composio_creates_state_token(self) -> None:
        """Composio connect calls create_oauth_state with correct params."""

        mock_composio = AsyncMock()
        mock_composio.connect_account = AsyncMock(
            return_value={
                "status": "pending",
                "redirect_url": "https://oauth.example.com/auth",
                "connection_id": "ca_initiated",
            }
        )

        mock_create_state = AsyncMock(return_value="state_abc123")

        with (
            patch(
                "app.services.integrations.integration_connection_service.get_composio_service",
                return_value=mock_composio,
            ),
            patch(
                "app.services.integrations.integration_connection_service.create_oauth_state",
                mock_create_state,
            ),
            patch(
                "app.services.integrations.integration_connection_service.update_user_integration_status",
                AsyncMock(return_value=True),
            ),
            patch(
                "app.services.integrations.integration_connection_service.attach_connected_account",
                AsyncMock(),
            ),
            patch(
                "app.services.integrations.integration_connection_service.get_account_record",
                AsyncMock(return_value=None),
            ),
        ):
            await connect_composio_integration(
                user_id=USER_ID,
                integration_id="slack",
                integration_name="Slack",
                provider="slack",
                redirect_path="/c",
            )

            mock_create_state.assert_called_once_with(
                user_id=USER_ID,
                redirect_path="/c",
                integration_id="slack",
            )

    async def test_connect_composio_sets_status_to_created(self) -> None:
        """Composio connect sets integration status to 'created' before redirect."""

        mock_composio = AsyncMock()
        mock_composio.connect_account = AsyncMock(
            return_value={
                "status": "pending",
                "redirect_url": "https://oauth.example.com/auth",
                "connection_id": "ca_initiated",
            }
        )

        mock_update_status = AsyncMock(return_value=True)
        mock_attach = AsyncMock()

        with (
            patch(
                "app.services.integrations.integration_connection_service.get_composio_service",
                return_value=mock_composio,
            ),
            patch(
                "app.services.integrations.integration_connection_service.create_oauth_state",
                AsyncMock(return_value="state_token"),
            ),
            patch(
                "app.services.integrations.integration_connection_service.update_user_integration_status",
                mock_update_status,
            ),
            patch(
                "app.services.integrations.integration_connection_service.attach_connected_account",
                mock_attach,
            ),
            patch(
                "app.services.integrations.integration_connection_service.get_account_record",
                AsyncMock(return_value=None),
            ),
        ):
            await connect_composio_integration(
                user_id=USER_ID,
                integration_id="gmail",
                integration_name="Gmail",
                provider="gmail",
                redirect_path="/integrations",
            )

            # `created` before the redirect, so an abandoned connect still leaves a
            # record; the pending account id rides on this attempt's OAuth state.
            assert mock_update_status.await_args_list == [call(USER_ID, "gmail", "created")]
            mock_attach.assert_awaited_once_with("state_token", "ca_initiated")


# ---------------------------------------------------------------------------
# Tests — Disconnect Integration
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestDisconnectIntegration:
    """disconnect_integration: cleanup for different managed_by types."""

    @pytest.fixture(autouse=True)
    def _scout_store(self) -> Iterator[None]:
        with (
            patch.object(scouts_repository, "delete_for", AsyncMock()),
            patch.object(signal_memory_repository, "delete_for_integration", AsyncMock()),
        ):
            yield

    async def test_disconnect_composio_integration(self) -> None:
        """Disconnecting a Composio integration revokes every account the user holds on it."""

        gmail_config = get_integration_by_id("gmail")
        assert gmail_config is not None

        mock_composio = AsyncMock()
        mock_composio.delete_all_connected_accounts = AsyncMock(return_value=2)

        resolved = ResolvedIntegration(
            integration_id="gmail",
            name="Gmail",
            description="Email",
            category="communication",
            managed_by="composio",
            source="platform",
            requires_auth=True,
            auth_type="oauth",
            mcp_config=None,
            platform_integration=gmail_config,
            custom_doc=None,
        )

        with (
            patch.object(IntegrationResolver, "resolve", AsyncMock(return_value=resolved)),
            patch(
                "app.services.integrations.integration_connection_service.get_composio_service",
                return_value=mock_composio,
            ),
            patch(
                "app.services.integrations.integration_connection_service.remove_user_integration",
                AsyncMock(return_value=True),
            ),
            patch(
                "app.services.integrations.integration_connection_service.get_integration_by_id",
                return_value=gmail_config,
            ),
        ):
            result = await disconnect_integration(USER_ID, "gmail")

            assert result.integration_id == "gmail"
            assert "disconnected" in result.message.lower()
            mock_composio.delete_all_connected_accounts.assert_called_once_with(
                user_id=USER_ID, provider="gmail"
            )

    async def test_disconnect_mcp_integration(self) -> None:
        """Disconnecting an MCP integration calls mcp_client.disconnect and removes record."""

        resolved = ResolvedIntegration(
            integration_id="deepwiki",
            name="DeepWiki",
            description="AI docs",
            category="developer",
            managed_by="mcp",
            source="platform",
            requires_auth=False,
            auth_type="none",
            mcp_config=MCPConfig(server_url="https://mcp.deepwiki.com/mcp"),
            platform_integration=get_integration_by_id("deepwiki"),
            custom_doc=None,
        )

        mock_mcp_client = AsyncMock()
        mock_mcp_client.disconnect = AsyncMock()

        with (
            patch.object(IntegrationResolver, "resolve", AsyncMock(return_value=resolved)),
            patch(
                "app.services.integrations.integration_connection_service.get_mcp_client",
                AsyncMock(return_value=mock_mcp_client),
            ),
            patch(
                "app.services.integrations.integration_connection_service.remove_user_integration",
                AsyncMock(return_value=True),
            ),
        ):
            result = await disconnect_integration(USER_ID, "deepwiki")

            assert result.integration_id == "deepwiki"
            mock_mcp_client.disconnect.assert_called_once_with("deepwiki")

    async def test_disconnect_unknown_integration_raises(self) -> None:
        """Disconnecting a non-existent integration raises ValueError."""

        with patch.object(IntegrationResolver, "resolve", AsyncMock(return_value=None)):
            with pytest.raises(ValueError, match="not found"):
                await disconnect_integration(USER_ID, "nonexistent_integration")

    async def test_disconnect_custom_integration_removes_record(self) -> None:
        """Disconnecting a custom integration calls mcp disconnect and removes user integration."""

        resolved = ResolvedIntegration(
            integration_id="my-custom-mcp",
            name="My Custom",
            description="Custom MCP server",
            category="custom",
            managed_by="mcp",
            source="custom",
            requires_auth=False,
            auth_type="none",
            mcp_config=MCPConfig(server_url="https://custom.example.com/mcp"),
            platform_integration=None,
            custom_doc={"integration_id": "my-custom-mcp", "created_by": USER_ID},
        )

        mock_mcp_client = AsyncMock()
        mock_remove = AsyncMock(return_value=True)
        mock_delete_custom = AsyncMock()

        with (
            patch.object(IntegrationResolver, "resolve", AsyncMock(return_value=resolved)),
            patch(
                "app.services.integrations.integration_connection_service.get_mcp_client",
                AsyncMock(return_value=mock_mcp_client),
            ),
            patch(
                "app.services.integrations.integration_connection_service.remove_user_integration",
                mock_remove,
            ),
            patch(
                "app.services.integrations.integration_connection_service.delete_custom_integration",
                mock_delete_custom,
            ),
        ):
            result = await disconnect_integration(USER_ID, "my-custom-mcp")

            assert result.integration_id == "my-custom-mcp"
            mock_mcp_client.disconnect.assert_called_once_with("my-custom-mcp")
            mock_remove.assert_called_once_with(USER_ID, "my-custom-mcp")
            mock_delete_custom.assert_called_once_with(USER_ID, "my-custom-mcp")


# ---------------------------------------------------------------------------
# Tests — Integration Status Connect -> Disconnect Lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.usefixtures("fake_redis")
class TestConnectionStatusLifecycle:
    """Full connect -> verify -> disconnect -> verify lifecycle."""

    async def test_connect_sets_connected_disconnect_removes(self) -> None:
        """Status transitions: created -> connected -> removed on disconnect."""
        repo = _FakeUserIntegrationRepo()

        with _patched_repo(repo):
            await update_user_integration_status(USER_ID, "gmail", IntegrationStatus.CREATED)
            assert repo.stored[0].status == "created"

            await update_user_integration_status(USER_ID, "gmail", IntegrationStatus.CONNECTED)
            doc = repo.stored[0]
            assert doc.status == "connected"
            assert doc.connected_at is not None

            removed = await remove_user_integration(USER_ID, "gmail")
            assert removed is True
            assert len(repo.stored) == 0


# ---------------------------------------------------------------------------
# Tests — Reconnection Flow
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.usefixtures("fake_redis")
class TestReconnectionFlow:
    """Connect -> disconnect -> reconnect without duplicate records."""

    async def test_reconnection_creates_fresh_record(self) -> None:
        """After disconnect+reconnect, only one record exists for the integration."""
        repo = _FakeUserIntegrationRepo()

        with _patched_repo(repo):
            # Connect
            await update_user_integration_status(USER_ID, "gmail", IntegrationStatus.CONNECTED)
            assert len(repo.stored) == 1

            # Disconnect
            await remove_user_integration(USER_ID, "gmail")
            assert len(repo.stored) == 0

            # Reconnect
            await update_user_integration_status(USER_ID, "gmail", IntegrationStatus.CONNECTED)
            assert len(repo.stored) == 1

            doc = repo.stored[0]
            assert doc.status == "connected"
            assert doc.user_id == USER_ID
            assert doc.integration_id == "gmail"

    async def test_reconnect_after_expiry_clears_the_expiry_stamps(self) -> None:
        """A reconnected integration must not read as connected-but-broken (stale expired_at/expired_reason cleared)."""
        repo = _FakeUserIntegrationRepo()

        with _patched_repo(repo):
            await update_user_integration_status(USER_ID, "gmail", IntegrationStatus.CONNECTED)
            await update_user_integration_status(
                USER_ID, "gmail", IntegrationStatus.EXPIRED, expired_reason="refresh_token_revoked"
            )

            expired = repo.stored[0]
            assert expired.status == "expired"
            assert expired.expired_at is not None
            assert expired.expired_reason == "refresh_token_revoked"

            await update_user_integration_status(USER_ID, "gmail", IntegrationStatus.CONNECTED)

            reconnected = repo.stored[0]
            assert reconnected.status == "connected"
            assert reconnected.expired_at is None
            assert reconnected.expired_reason is None


# ---------------------------------------------------------------------------
# Tests — Workflow Resume On Reconnect
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestWorkflowResumeOnReconnect:
    """resume_workflows_for_reconnected_integration: which paused workflows come back."""

    async def test_reconnect_leaves_workflows_waiting_on_another_integration_paused(
        self,
    ) -> None:
        """Reconnecting Gmail resumes only the Gmail workflow, not the whole paused batch."""
        notion_workflow = MagicMock(id="wf-notion", blocked_on_integrations=[])
        gmail_workflow = MagicMock(id="wf-gmail", blocked_on_integrations=[])

        with (
            patch("app.services.workflow.integration_pause.workflow_repository") as repo,
            patch(
                "app.services.workflow.integration_pause.compute_required_integrations"
            ) as required,
            patch("app.services.workflow.integration_pause.WorkflowService") as service,
            # Reconnect now resyncs todo subscriptions too; this test is about
            # which workflows come back, so the todo side is stubbed.
            patch(
                "app.services.workflow.integration_pause.resync_subscriptions_for_trigger_names",
                new_callable=AsyncMock,
            ),
        ):
            # Notion first: a resume that stopped at the first non-match would
            # never reach the Gmail workflow behind it.
            # The scan asks per pause reason; only the expired batch holds these two.
            repo.find_paused_for_reason = AsyncMock(
                side_effect=lambda user_id, reason: [notion_workflow, gmail_workflow]
                if reason is DeactivationReason.INTEGRATION_EXPIRED
                else []
            )
            repo.update_for_user = AsyncMock()
            required.side_effect = lambda steps, trigger: (
                {"gmail"} if steps is gmail_workflow.steps else {"notion"}
            )
            service.activate_workflow = AsyncMock()

            resumed = await resume_workflows_for_reconnected_integration(USER_ID, "gmail")

        assert resumed == 1
        service.activate_workflow.assert_awaited_once_with("wf-gmail", USER_ID)


# ---------------------------------------------------------------------------
# Tests — Multi-Provider Support
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.usefixtures("fake_redis")
class TestMultiProviderSupport:
    """Multiple integrations for the same user stored independently."""

    async def test_two_providers_stored_independently(self) -> None:
        """Gmail and Slack records are independent - connecting one does not affect the other."""
        repo = _FakeUserIntegrationRepo()

        with _patched_repo(repo):
            # Connect Gmail
            await update_user_integration_status(USER_ID, "gmail", IntegrationStatus.CONNECTED)
            # Connect Slack
            await update_user_integration_status(USER_ID, "slack", IntegrationStatus.CONNECTED)

        assert len(repo.stored) == 2

        gmail_doc = next(d for d in repo.stored if d.integration_id == "gmail")
        slack_doc = next(d for d in repo.stored if d.integration_id == "slack")

        assert gmail_doc.status == "connected"
        assert slack_doc.status == "connected"

    async def test_disconnecting_one_does_not_affect_other(self) -> None:
        """Removing Gmail leaves Slack untouched."""
        repo = _FakeUserIntegrationRepo()

        with _patched_repo(repo):
            await update_user_integration_status(USER_ID, "gmail", IntegrationStatus.CONNECTED)
            await update_user_integration_status(USER_ID, "slack", IntegrationStatus.CONNECTED)

            # Remove Gmail only
            await remove_user_integration(USER_ID, "gmail")

        assert len(repo.stored) == 1
        remaining = repo.stored[0]
        assert remaining.integration_id == "slack"
        assert remaining.status == "connected"

    async def test_different_users_same_provider_isolated(self) -> None:
        """Two users connecting Gmail have independent records."""
        repo = _FakeUserIntegrationRepo()

        with _patched_repo(repo):
            await update_user_integration_status(USER_ID, "gmail", IntegrationStatus.CONNECTED)
            await update_user_integration_status(USER_ID_2, "gmail", IntegrationStatus.CONNECTED)

        assert len(repo.stored) == 2

        user1_doc = next(d for d in repo.stored if d.user_id == USER_ID)
        user2_doc = next(d for d in repo.stored if d.user_id == USER_ID_2)

        assert user1_doc.integration_id == "gmail"
        assert user2_doc.integration_id == "gmail"


# ---------------------------------------------------------------------------
# Tests — Integration Resolver
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestIntegrationResolver:
    """IntegrationResolver.resolve: platform and custom integration lookup."""

    async def test_resolve_platform_integration(self) -> None:
        """Resolving a known platform integration returns platform source."""
        resolved = await IntegrationResolver.resolve("gmail")

        assert resolved is not None
        assert resolved.integration_id == "gmail"
        assert resolved.source == "platform"
        assert resolved.name == "Gmail"
        assert resolved.managed_by == "composio"
        assert resolved.requires_auth is True
        assert resolved.auth_type == "oauth"
        assert resolved.platform_integration is not None
        assert resolved.custom_doc is None

    async def test_resolve_mcp_platform_integration(self) -> None:
        """Resolving an MCP platform integration returns correct config."""
        resolved = await IntegrationResolver.resolve("deepwiki")

        assert resolved is not None
        assert resolved.integration_id == "deepwiki"
        assert resolved.source == "platform"
        assert resolved.managed_by == "mcp"
        assert resolved.mcp_config is not None
        assert resolved.mcp_config.server_url == "https://mcp.deepwiki.com/mcp"
        assert resolved.requires_auth is False

    async def test_resolve_custom_integration_from_mongodb(self) -> None:
        """Resolving a custom integration falls back to MongoDB."""
        custom = Integration.model_validate(
            {
                "integration_id": "my-custom-server",
                "name": "My Custom Server",
                "description": "A custom MCP server",
                "category": "custom",
                "managed_by": "mcp",
                "requires_auth": False,
                "auth_type": "none",
                "mcp_config": {
                    "server_url": "https://custom.example.com/mcp",
                    "requires_auth": False,
                },
            }
        )

        with patch(
            "app.services.integrations.integration_resolver.integration_repository.get_custom",
            AsyncMock(return_value=custom),
        ):
            resolved = await IntegrationResolver.resolve("my-custom-server")

        assert resolved is not None
        assert resolved.integration_id == "my-custom-server"
        assert resolved.source == "custom"
        assert resolved.managed_by == "mcp"
        assert resolved.mcp_config is not None
        assert resolved.mcp_config.server_url == "https://custom.example.com/mcp"
        assert resolved.custom_doc is not None

    async def test_resolve_nonexistent_returns_none(self) -> None:
        """Resolving a non-existent integration returns None."""
        with patch(
            "app.services.integrations.integration_resolver.integration_repository.get_custom",
            AsyncMock(return_value=None),
        ):
            resolved = await IntegrationResolver.resolve("does_not_exist_xyz")
            assert resolved is None

    async def test_resolve_platform_takes_priority_over_custom(self) -> None:
        """Platform integration is returned even if a custom doc exists with same ID."""
        # "gmail" exists in OAUTH_INTEGRATIONS, so even if MongoDB had a doc
        # with integration_id="gmail", the platform one wins.
        mock_get = AsyncMock(
            return_value=Integration.model_validate(
                {
                    "integration_id": "gmail",
                    "name": "Fake Gmail",
                    "description": "custom",
                    "category": "custom",
                    "managed_by": "mcp",
                }
            )
        )
        with patch(
            "app.services.integrations.integration_resolver.integration_repository.get_custom",
            mock_get,
        ):
            resolved = await IntegrationResolver.resolve("gmail")

        assert resolved is not None
        assert resolved.source == "platform"
        assert resolved.name == "Gmail"  # Not "Fake Gmail"
        # The custom-integration repository lookup is never reached for a platform id.
        mock_get.assert_not_called()

    async def test_get_mcp_config_for_mcp_integration(self) -> None:
        """get_mcp_config returns MCPConfig for MCP-based integrations."""
        config = await IntegrationResolver.get_mcp_config("deepwiki")

        assert config is not None
        assert isinstance(config, MCPConfig)
        assert config.server_url == "https://mcp.deepwiki.com/mcp"

    async def test_get_mcp_config_for_non_mcp_returns_none(self) -> None:
        """get_mcp_config returns None for Composio-managed integrations."""
        config = await IntegrationResolver.get_mcp_config("gmail")
        assert config is None


# ---------------------------------------------------------------------------
# Tests — OAuth Config Helpers
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestOAuthConfigHelpers:
    """Static configuration helpers from oauth_config module."""

    def test_get_integration_by_id_found(self) -> None:
        """Known integration ID returns the OAuthIntegration object."""
        integration = get_integration_by_id("gmail")
        assert integration is not None
        assert integration.id == "gmail"
        assert integration.name == "Gmail"
        assert isinstance(integration, OAuthIntegration)

    def test_get_integration_by_id_not_found(self) -> None:
        """Unknown integration ID returns None."""
        assert get_integration_by_id("nonexistent_xyz") is None

    def test_oauth_integrations_list_not_empty(self) -> None:
        """OAUTH_INTEGRATIONS contains at least one integration."""
        assert len(OAUTH_INTEGRATIONS) > 0

    def test_all_integrations_have_required_fields(self) -> None:
        """Every integration in the config has id, name, provider, managed_by."""
        for integration in OAUTH_INTEGRATIONS:
            assert integration.id, f"Integration missing id: {integration}"
            assert integration.name, f"Integration {integration.id} missing name"
            assert integration.provider, f"Integration {integration.id} missing provider"
            assert integration.managed_by in ("composio", "mcp", "internal"), (
                f"Integration {integration.id} has invalid managed_by: {integration.managed_by}"
            )


# ---------------------------------------------------------------------------
# Tests — Build Integrations Config
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestBuildIntegrationsConfig:
    """build_integrations_config: cached config response builder."""

    def test_build_excludes_internal_integrations(self) -> None:
        """Internal integrations (todos, reminders, etc.) are excluded from config."""

        # Clear lru_cache to ensure fresh result
        build_integrations_config.cache_clear()

        config = build_integrations_config()

        internal_ids = [i.id for i in OAUTH_INTEGRATIONS if i.managed_by == "internal"]
        config_ids = [item.id for item in config.integrations]

        for internal_id in internal_ids:
            assert internal_id not in config_ids, (
                f"Internal integration {internal_id} should be excluded"
            )

    def test_build_includes_available_integrations(self) -> None:
        """Available non-internal integrations are included."""

        build_integrations_config.cache_clear()
        config = build_integrations_config()

        config_ids = [item.id for item in config.integrations]
        assert "gmail" in config_ids
        assert "slack" in config_ids

    def test_build_config_items_have_slug(self) -> None:
        """Every config item has a slug field set."""

        build_integrations_config.cache_clear()
        config = build_integrations_config()

        for item in config.integrations:
            assert item.slug, f"Integration {item.id} missing slug"


# ---------------------------------------------------------------------------
# Tests — MCP Integration Connection
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestMCPIntegrationConnection:
    """connect_mcp_integration: unauthenticated and bearer token flows."""

    async def test_connect_unauthenticated_mcp_returns_connected(self) -> None:
        """Connecting a no-auth MCP integration returns 'connected' with tool count."""

        mock_mcp_client = AsyncMock()
        mock_mcp_client.connect = AsyncMock(return_value=["tool_a", "tool_b", "tool_c"])

        with (
            patch(
                "app.services.integrations.integration_connection_service.get_mcp_client",
                AsyncMock(return_value=mock_mcp_client),
            ),
            patch(
                "app.services.integrations.integration_connection_service.invalidate_user_integration_caches",
                AsyncMock(),
            ),
        ):
            response = await connect_mcp_integration(
                user_id=USER_ID,
                integration_id="deepwiki",
                integration_name="DeepWiki",
                requires_auth=False,
                redirect_path="/integrations",
            )

            assert response.status == "connected"
            assert response.tools_count == 3
            assert response.integration_id == "deepwiki"

    async def test_connect_bearer_token_mcp_stores_and_connects(self) -> None:
        """Bearer token flow stores token, connects, and updates status."""

        mock_mcp_client = AsyncMock()
        mock_mcp_client.connect = AsyncMock(return_value=["tool_1"])

        mock_token_store = AsyncMock()
        mock_token_store.store_bearer_token = AsyncMock()

        with (
            patch(
                "app.services.integrations.integration_connection_service.get_mcp_client",
                AsyncMock(return_value=mock_mcp_client),
            ),
            patch(
                "app.services.integrations.integration_connection_service.MCPTokenStore",
                return_value=mock_token_store,
            ),
            patch(
                "app.services.integrations.integration_connection_service.update_user_integration_status",
                AsyncMock(return_value=True),
            ),
            # Bearer success path: invalidate_user_integration_caches is NOT called;
            # only update_user_integration_status is (no patch needed for caches here)
        ):
            response = await connect_mcp_integration(
                user_id=USER_ID,
                integration_id="custom-api",
                integration_name="Custom API",
                requires_auth=False,
                redirect_path="/integrations",
                bearer_token="sk-test-bearer-token",
            )

            assert response.status == "connected"
            assert response.tools_count == 1
            mock_token_store.store_bearer_token.assert_called_once_with(
                "custom-api", "sk-test-bearer-token"
            )

    async def test_connect_bearer_token_failure_rolls_back(self) -> None:
        """Bearer token flow cleans up credentials on connection failure."""

        mock_mcp_client = AsyncMock()
        mock_mcp_client.connect = AsyncMock(side_effect=Exception("Connection refused"))

        mock_token_store = AsyncMock()
        mock_token_store.store_bearer_token = AsyncMock()
        mock_token_store.delete_credentials = AsyncMock()

        with (
            patch(
                "app.services.integrations.integration_connection_service.get_mcp_client",
                AsyncMock(return_value=mock_mcp_client),
            ),
            patch(
                "app.services.integrations.integration_connection_service.MCPTokenStore",
                return_value=mock_token_store,
            ),
            patch(
                "app.services.integrations.integration_connection_service.invalidate_user_integration_caches",
                AsyncMock(),
            ),
            patch(
                "app.services.integrations.integration_connection_service.update_user_integration_status",
                AsyncMock(return_value=True),
            ) as update_status,
        ):
            response = await connect_mcp_integration(
                user_id=USER_ID,
                integration_id="broken-api",
                integration_name="Broken API",
                requires_auth=False,
                redirect_path="/integrations",
                bearer_token="sk-bad-token",
            )

            assert response.status == "error"
            assert response.error is not None
            mock_token_store.delete_credentials.assert_called_once_with("broken-api")
            update_status.assert_awaited_once_with(USER_ID, "broken-api", "created")

    async def test_connect_auth_required_mcp_returns_redirect(self) -> None:
        """MCP integration requiring OAuth returns redirect with auth URL."""

        with (
            patch(
                "app.services.integrations.integration_connection_service.get_mcp_client",
                AsyncMock(return_value=AsyncMock()),
            ),
            patch(
                "app.services.integrations.integration_connection_service.build_oauth_auth_url",
                AsyncMock(return_value="https://auth.example.com/oauth?client_id=abc"),
            ),
            patch(
                "app.services.integrations.integration_connection_service.update_user_integration_status",
                AsyncMock(return_value=True),
            ),
            patch(
                "app.services.integrations.integration_connection_service.get_mcp_oauth_redirect_uri",
                return_value="https://api.example.com/integrations/callback",
            ),
        ):
            response = await connect_mcp_integration(
                user_id=USER_ID,
                integration_id="linear",
                integration_name="Linear",
                requires_auth=True,
                redirect_path="/integrations",
                is_platform=True,
            )

            assert response.status == "redirect"
            assert response.redirect_url is not None
            assert "auth.example.com" in response.redirect_url


# ---------------------------------------------------------------------------
# Tests — Multiple accounts on one Composio integration
# ---------------------------------------------------------------------------

LIFECYCLE = "app.services.integrations.integration_account_lifecycle"


class _Composio:
    """Composio at its client seam: who each connected account is, and which ones were revoked."""

    def __init__(self, emails: dict[str, str]) -> None:
        self.emails = emails
        self.service = MagicMock()
        self.service.delete_connected_account = AsyncMock()
        self.service.composio.tools.execute = MagicMock(side_effect=self._profile)

    def _profile(self, **kwargs: Any) -> dict[str, Any]:
        email = self.emails[kwargs["connected_account_id"]]
        return {"successful": True, "data": {"emailAddress": email}, "error": None}

    @property
    def revoked(self) -> list[str]:
        return [c.args[0] for c in self.service.delete_connected_account.await_args_list]


@pytest.mark.integration
class TestMultipleAccounts:
    """Real lifecycle + account services against the in-memory repository; Composio mocked at its client."""

    @pytest.fixture
    def repo(self, fake_redis: object) -> Iterator[_FakeUserIntegrationRepo]:
        repository = _FakeUserIntegrationRepo()
        with _patched_repo(repository):
            yield repository

    @pytest.fixture
    def composio(self) -> Iterator[_Composio]:
        fake = _Composio(
            {
                "ca_work": "work@acme.com",
                "ca_home": "me@gmail.com",
                "ca_work_again": "work@acme.com",
                **{f"ca_{n}": f"user{n}@acme.com" for n in range(10)},
            }
        )
        with (
            patch(f"{LIFECYCLE}.get_composio_service", return_value=fake.service),
            patch(
                "app.services.integrations.account_identity.get_composio_service",
                return_value=fake.service,
            ),
            patch(f"{LIFECYCLE}.capture"),
        ):
            yield fake

    @pytest.fixture
    def resync(self) -> Iterator[AsyncMock]:
        with patch(f"{LIFECYCLE}.resync_primary_bound_triggers", AsyncMock()) as resync:
            yield resync

    @staticmethod
    def _gaia(repo: _FakeUserIntegrationRepo, provider_id: str) -> str:
        """GAIA's id for the account the provider knows as provider_id."""
        account = repo.docs[(USER_ID, "gmail")].find_provider_account(provider_id)
        assert account is not None
        return account.id

    @staticmethod
    def _gmail() -> OAuthIntegration:
        gmail = get_integration_by_id("gmail")
        assert gmail is not None
        return gmail

    async def test_the_first_account_becomes_primary_named_by_its_identity(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio
    ) -> None:
        connected = await record_connected_account(USER_ID, self._gmail(), "ca_work")

        assert isinstance(connected, AccountConnected)
        assert connected.primary_changed is True
        assert connected.outcome is AccountConnectOutcome.ADDED
        doc = repo.docs[(USER_ID, "gmail")]
        assert doc.status == "connected"
        assert doc.primary_account_id == self._gaia(repo, "ca_work")
        assert [(a.label, a.identity) for a in doc.accounts] == [
            ("work@acme.com", {"email": "work@acme.com"})
        ]

    async def test_a_second_mailbox_is_added_beside_the_primary(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio
    ) -> None:
        await record_connected_account(USER_ID, self._gmail(), "ca_work")

        connected = await record_connected_account(USER_ID, self._gmail(), "ca_home")

        assert isinstance(connected, AccountConnected)
        assert connected.primary_changed is False
        # Another mailbox on a connected integration is a new connect, not a reconnect.
        assert connected.outcome is AccountConnectOutcome.ADDED
        doc = repo.docs[(USER_ID, "gmail")]
        assert [a.label for a in doc.accounts] == ["work@acme.com", "me@gmail.com"]
        assert doc.primary_account_id == self._gaia(repo, "ca_work")
        assert composio.revoked == []

    async def test_adding_a_mailbox_already_connected_replaces_it_and_says_so(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio
    ) -> None:
        """The new grant takes the old one's place, nickname and primacy included; nothing is added."""
        await record_connected_account(USER_ID, self._gmail(), "ca_work")
        await update_account(
            USER_ID,
            "gmail",
            self._gaia(repo, "ca_work"),
            nickname="Work",
            rename=True,
            make_primary=False,
        )

        work_id = self._gaia(repo, "ca_work")

        connected = await record_connected_account(USER_ID, self._gmail(), "ca_work_again")

        assert isinstance(connected, AccountConnected)
        assert connected.outcome is AccountConnectOutcome.ALREADY_CONNECTED
        # Same identity, same GAIA account: what points at it outlives the provider swap,
        # while the primary's provider-bound triggers must move to the new grant.
        assert (connected.primary_changed, connected.primary_restored) == (False, True)
        doc = repo.docs[(USER_ID, "gmail")]
        assert [(a.id, a.connected_account_id, a.display_name) for a in doc.accounts] == [
            (work_id, "ca_work_again", "Work")
        ]
        assert doc.primary_account_id == work_id
        assert composio.revoked == ["ca_work"]

    async def test_adding_the_identity_of_an_expired_account_is_a_reconnect(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio
    ) -> None:
        await record_connected_account(USER_ID, self._gmail(), "ca_work")
        await expire_account(USER_ID, "gmail", "ca_work", trigger="webhook")

        connected = await record_connected_account(USER_ID, self._gmail(), "ca_work_again")

        assert isinstance(connected, AccountConnected)
        assert connected.outcome is AccountConnectOutcome.RECONNECTED
        assert [a.status for a in repo.docs[(USER_ID, "gmail")].accounts] == ["connected"]

    async def test_an_expired_account_signed_back_in_is_restored_in_place(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio
    ) -> None:
        await record_connected_account(USER_ID, self._gmail(), "ca_work")
        await record_connected_account(USER_ID, self._gmail(), "ca_home")
        await update_account(
            USER_ID,
            "gmail",
            self._gaia(repo, "ca_work"),
            nickname="Work",
            rename=True,
            make_primary=False,
        )
        await expire_account(USER_ID, "gmail", "ca_work", trigger="webhook", reason="expired")

        connected = await record_connected_account(USER_ID, self._gmail(), "ca_work")

        assert isinstance(connected, AccountConnected)
        assert connected.outcome is AccountConnectOutcome.RECONNECTED
        assert connected.primary_restored is True
        assert connected.primary_changed is False
        doc = repo.docs[(USER_ID, "gmail")]
        assert [
            (a.connected_account_id, a.display_name, a.status, a.expired_at, a.expired_reason)
            for a in doc.accounts
        ] == [
            ("ca_work", "Work", "connected", None, None),
            ("ca_home", "me@gmail.com", "connected", None, None),
        ]
        assert doc.primary_account_id == self._gaia(repo, "ca_work")
        assert composio.revoked == []

    async def test_restoring_a_secondary_account_leaves_the_primary_alone(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio
    ) -> None:
        await record_connected_account(USER_ID, self._gmail(), "ca_work")
        await record_connected_account(USER_ID, self._gmail(), "ca_home")
        await expire_account(USER_ID, "gmail", "ca_home", trigger="webhook")

        connected = await record_connected_account(USER_ID, self._gmail(), "ca_home")

        assert isinstance(connected, AccountConnected)
        assert connected.primary_restored is False
        assert repo.docs[(USER_ID, "gmail")].primary_account_id == self._gaia(repo, "ca_work")

    async def test_signing_an_expired_account_in_as_someone_new_renames_it(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio
    ) -> None:
        """The account now holds the other person's grant, so the old nickname no longer fits."""
        await record_connected_account(USER_ID, self._gmail(), "ca_work")
        await update_account(
            USER_ID,
            "gmail",
            self._gaia(repo, "ca_work"),
            nickname="Work",
            rename=True,
            make_primary=False,
        )
        await expire_account(USER_ID, "gmail", "ca_work", trigger="webhook")
        composio.emails["ca_work"] = "someone.else@acme.com"

        connected = await record_connected_account(USER_ID, self._gmail(), "ca_work")

        assert isinstance(connected, AccountConnected)
        assert connected.outcome is AccountConnectOutcome.RECONNECTED
        [account] = repo.docs[(USER_ID, "gmail")].accounts
        assert (account.display_name, account.identity, account.status) == (
            "someone.else@acme.com",
            {"email": "someone.else@acme.com"},
            "connected",
        )

    async def test_signing_an_expired_account_in_as_another_connected_one_drops_it(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio, resync: AsyncMock
    ) -> None:
        """Keeping it would leave two entries acting as one mailbox under different names."""
        await record_connected_account(USER_ID, self._gmail(), "ca_work")
        await record_connected_account(USER_ID, self._gmail(), "ca_home")
        await expire_account(USER_ID, "gmail", "ca_work", trigger="webhook")
        composio.emails["ca_work"] = "me@gmail.com"

        connected = await record_connected_account(USER_ID, self._gmail(), "ca_work")

        assert isinstance(connected, AccountConnected)
        assert connected.outcome is AccountConnectOutcome.ALREADY_CONNECTED
        assert connected.account.connected_account_id == "ca_home"
        doc = repo.docs[(USER_ID, "gmail")]
        assert [a.connected_account_id for a in doc.accounts] == ["ca_home"]
        assert doc.primary_account_id == self._gaia(repo, "ca_home")
        assert composio.revoked == ["ca_work"]
        resync.assert_awaited_once_with(USER_ID, self._gmail())

    async def test_a_callback_for_a_working_account_already_recorded_changes_nothing(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio
    ) -> None:
        await record_connected_account(USER_ID, self._gmail(), "ca_work")

        connected = await record_connected_account(USER_ID, self._gmail(), "ca_work")

        assert isinstance(connected, AccountConnected)
        assert connected.outcome is AccountConnectOutcome.ALREADY_CONNECTED
        assert [a.connected_account_id for a in repo.docs[(USER_ID, "gmail")].accounts] == [
            "ca_work"
        ]

    async def test_a_new_identity_over_the_limit_is_revoked_and_rejected(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio
    ) -> None:
        for n in range(MAX_ACCOUNTS_PER_INTEGRATION):
            await record_connected_account(USER_ID, self._gmail(), f"ca_{n}")

        outcome = await record_connected_account(USER_ID, self._gmail(), "ca_home")

        assert outcome == AccountLimitReached(limit=MAX_ACCOUNTS_PER_INTEGRATION)
        assert len(repo.docs[(USER_ID, "gmail")].accounts) == MAX_ACCOUNTS_PER_INTEGRATION
        assert composio.revoked == ["ca_home"]

    async def test_removing_the_primary_promotes_the_oldest_live_account(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio, resync: AsyncMock
    ) -> None:
        for account_id in ("ca_work", "ca_home", "ca_0"):
            await record_connected_account(USER_ID, self._gmail(), account_id)

        doc = await remove_account(USER_ID, "gmail", self._gaia(repo, "ca_work"))

        assert doc is not None
        assert doc.primary_account_id == self._gaia(repo, "ca_home")
        assert [a.connected_account_id for a in doc.accounts] == ["ca_home", "ca_0"]
        assert composio.revoked == ["ca_work"]
        # Workflow triggers lived on the removed primary.
        resync.assert_awaited_once_with(USER_ID, self._gmail())

    async def test_removing_a_secondary_account_leaves_triggers_alone(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio, resync: AsyncMock
    ) -> None:
        await record_connected_account(USER_ID, self._gmail(), "ca_work")
        await record_connected_account(USER_ID, self._gmail(), "ca_home")

        await remove_account(USER_ID, "gmail", self._gaia(repo, "ca_home"))

        assert repo.docs[(USER_ID, "gmail")].primary_account_id == self._gaia(repo, "ca_work")
        resync.assert_not_awaited()

    async def test_removing_the_last_account_is_a_full_disconnect(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio
    ) -> None:
        await record_connected_account(USER_ID, self._gmail(), "ca_work")

        with patch(f"{LIFECYCLE}.disconnect_integration", AsyncMock()) as disconnect:
            doc = await remove_account(USER_ID, "gmail", self._gaia(repo, "ca_work"))

        assert doc is None
        disconnect.assert_awaited_once_with(USER_ID, "gmail")

    async def test_making_an_account_primary_moves_the_triggers_onto_it(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio, resync: AsyncMock
    ) -> None:
        await record_connected_account(USER_ID, self._gmail(), "ca_work")
        await record_connected_account(USER_ID, self._gmail(), "ca_home")

        doc = await update_account(
            USER_ID,
            "gmail",
            self._gaia(repo, "ca_home"),
            nickname=None,
            rename=False,
            make_primary=True,
        )

        assert doc.primary_account_id == self._gaia(repo, "ca_home")
        resync.assert_awaited_once_with(USER_ID, self._gmail())

    async def test_an_expired_account_cannot_be_made_primary(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio
    ) -> None:
        await record_connected_account(USER_ID, self._gmail(), "ca_work")
        await record_connected_account(USER_ID, self._gmail(), "ca_home")
        await expire_account(USER_ID, "gmail", "ca_home", trigger="webhook")

        with pytest.raises(AppError) as exc:
            await update_account(
                USER_ID,
                "gmail",
                self._gaia(repo, "ca_home"),
                nickname=None,
                rename=False,
                make_primary=True,
            )

        assert exc.value.status_code == 409
        assert repo.docs[(USER_ID, "gmail")].primary_account_id == self._gaia(repo, "ca_work")

    async def test_an_unreadable_identity_still_keeps_the_account_under_a_numbered_label(
        self, repo: _FakeUserIntegrationRepo, composio: _Composio
    ) -> None:
        composio.service.composio.tools.execute.side_effect = RuntimeError("profile down")

        await record_connected_account(USER_ID, self._gmail(), "ca_work")

        (account,) = repo.docs[(USER_ID, "gmail")].accounts
        assert account.label == "Gmail account 1"
        assert account.identity == {}
