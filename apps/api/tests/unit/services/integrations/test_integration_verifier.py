"""Unit tests for the provider-confirmed integration verifier."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.integrations import IntegrationStatus
from app.models.integration_models import UserIntegrationDocument
from app.services.integrations.integration_verifier import (
    reconcile_stale_integrations,
    verify_user_integration,
)

pytestmark = pytest.mark.unit

MODULE = "app.services.integrations.integration_verifier"
USER_ID = "user123"


def _doc(
    integration_id: str,
    status: IntegrationStatus,
    *,
    connected_at: datetime | None = None,
    last_verified_at: datetime | None = None,
) -> UserIntegrationDocument:
    return UserIntegrationDocument(
        user_id=USER_ID,
        integration_id=integration_id,
        status=status,
        connected_at=connected_at,
        last_verified_at=last_verified_at,
    )


@pytest.fixture
def mock_repo():
    with patch(f"{MODULE}.user_integration_repository") as repo:
        repo.record_verification = AsyncMock(return_value=True)
        yield repo


def _composio(integration_id: str, provider: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=integration_id, managed_by="composio", provider=provider, mcp_config=None
    )


def _auth_mcp(integration_id: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=integration_id,
        managed_by="mcp",
        provider=integration_id,
        mcp_config=SimpleNamespace(requires_auth=True),
    )


class TestVerifyComposio:
    async def test_a_created_row_the_provider_confirms_becomes_connected(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(return_value=_doc("gmail", IntegrationStatus.CREATED))
        service = MagicMock()
        service.check_connection_status = AsyncMock(return_value={"gmail": True})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(f"{MODULE}.get_composio_service", return_value=service),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CONNECTED
        recorded = mock_repo.record_verification.await_args
        assert recorded.kwargs["status"] is IntegrationStatus.CONNECTED

    async def test_a_created_row_the_provider_denies_stays_created(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(return_value=_doc("gmail", IntegrationStatus.CREATED))
        service = MagicMock()
        service.check_connection_status = AsyncMock(return_value={"gmail": False})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(f"{MODULE}.get_composio_service", return_value=service),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CREATED

    async def test_a_connected_row_is_never_demoted_on_a_negative_read(self, mock_repo):
        """A Composio outage reads every provider False; demoting on it would mass-expire live grants."""
        mock_repo.get_for_user = AsyncMock(return_value=_doc("gmail", IntegrationStatus.CONNECTED))
        service = MagicMock()
        service.check_connection_status = AsyncMock(return_value={"gmail": False})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(f"{MODULE}.get_composio_service", return_value=service),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CONNECTED


class TestVerifyMcp:
    async def test_a_dead_credential_expires_a_previously_connected_row(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(
            return_value=_doc(
                "posthog",
                IntegrationStatus.CONNECTED,
                connected_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        store = MagicMock()
        store.are_connected = AsyncMock(return_value={"posthog": False})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_auth_mcp("posthog")),
            patch(f"{MODULE}.MCPTokenStore", return_value=store),
        ):
            result = await verify_user_integration(USER_ID, "posthog")

        assert result is IntegrationStatus.EXPIRED

    async def test_a_never_connected_mcp_stays_created(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(return_value=_doc("posthog", IntegrationStatus.CREATED))
        store = MagicMock()
        store.are_connected = AsyncMock(return_value={"posthog": False})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_auth_mcp("posthog")),
            patch(f"{MODULE}.MCPTokenStore", return_value=store),
        ):
            result = await verify_user_integration(USER_ID, "posthog")

        assert result is IntegrationStatus.CREATED


class TestVerifyGuards:
    async def test_an_unverifiable_provider_returns_stored_without_writing(self, mock_repo):
        """A provider that cannot be asked must not stamp a false verification."""
        mock_repo.get_for_user = AsyncMock(return_value=_doc("gmail", IntegrationStatus.CREATED))

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(
                f"{MODULE}.get_composio_service",
                side_effect=RuntimeError("provider unavailable"),
            ),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CREATED
        mock_repo.record_verification.assert_not_awaited()

    async def test_no_row_is_none_and_writes_nothing(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(return_value=None)

        result = await verify_user_integration(USER_ID, "gmail")

        assert result is None
        mock_repo.record_verification.assert_not_awaited()

    async def test_a_fresh_same_status_skips_the_write(self, mock_repo):
        mock_repo.get_for_user = AsyncMock(
            return_value=_doc(
                "gmail",
                IntegrationStatus.CONNECTED,
                last_verified_at=datetime.now(UTC),
            )
        )
        service = MagicMock()
        service.check_connection_status = AsyncMock(return_value={"gmail": True})

        with (
            patch(f"{MODULE}.get_integration_by_id", return_value=_composio("gmail", "gmail")),
            patch(f"{MODULE}.get_composio_service", return_value=service),
        ):
            result = await verify_user_integration(USER_ID, "gmail")

        assert result is IntegrationStatus.CONNECTED
        mock_repo.record_verification.assert_not_awaited()


class TestReconcile:
    async def test_a_failing_row_does_not_stop_the_sweep(self, mock_repo):
        rows = [
            _doc("gmail", IntegrationStatus.CREATED),
            _doc("slack", IntegrationStatus.CREATED),
        ]
        mock_repo.list_unverified = AsyncMock(return_value=rows)

        async def flaky(_user: str, _iid: str) -> IntegrationStatus:
            raise RuntimeError("provider down")

        with (
            patch(f"{MODULE}.verify_user_integration", side_effect=flaky),
            patch(f"{MODULE}.log") as mock_log,
        ):
            verified = await reconcile_stale_integrations(limit=5)

        assert verified == 0
        mock_log.warning.assert_called()
