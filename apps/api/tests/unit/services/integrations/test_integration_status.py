"""Unit tests for the cached integration-status reader."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from tests.connector_factories import approval_of, make_connector_doc, make_connector_spec

from app.constants.integrations import IntegrationStatus
from app.constants.log_tags import LogTag
from app.models.integration_models import UserIntegrationDocument
from app.services.integrations.integration_status import get_all_integrations_status
from app.utils.exceptions import ProviderNotConfiguredError
from shared.py.wide_events import OAuthContext

pytestmark = pytest.mark.unit
_LISTING = "app.services.integrations.user_integrations"


@pytest.fixture(autouse=True)
def bypass_cacheable():
    """Bypass the @Cacheable decorator so tests call the real function.

    The Cacheable wrapper (defined in app.decorators.caching) closes over
    get_cache / set_cache imported from app.db.redis.  Patching them there
    ensures every cached call goes straight through to the wrapped function.
    """
    with (
        patch("app.db.redis.redis_cache.get", new_callable=AsyncMock, return_value=None),
        patch("app.db.redis.redis_cache.set", new_callable=AsyncMock),
    ):
        yield


def _ui_doc(integration_id: str, status: IntegrationStatus) -> UserIntegrationDocument:
    """Build a UserIntegrationDocument as list_for_user would return it."""
    return UserIntegrationDocument(user_id="user123", integration_id=integration_id, status=status)


@pytest.fixture
def mock_composio_service():
    mock_service = AsyncMock()
    mock_service.check_connection_status = AsyncMock(return_value={})
    with patch(
        "app.services.integrations.integration_status.get_composio_service",
        return_value=mock_service,
    ):
        yield mock_service


@pytest.fixture
def mock_user_integration_repo():
    with patch(
        "app.services.integrations.integration_status.user_integration_repository"
    ) as mock_repo:
        mock_repo.list_for_user = AsyncMock(return_value=[])
        yield mock_repo


@pytest.fixture
def mock_integration_repo():
    with patch("app.services.integrations.user_integrations.integration_repository") as mock_repo:
        mock_repo.find_by_ids = AsyncMock(return_value=[])
        yield mock_repo


class TestGetAllIntegrationsStatus:
    """Tests for get_all_integrations_status.

    Note: The @Cacheable decorator is bypassed in tests via the autouse
    bypass_cacheable fixture, so each call hits the real function body.
    """

    async def test_unavailable_integrations_marked_false(
        self,
        mock_user_integration_repo,
        mock_composio_service,
    ):
        """Integrations with available=False should always return False."""
        unavailable = MagicMock()
        unavailable.available = False
        unavailable.id = "disabled_integration"
        unavailable.managed_by = "composio"

        with patch(
            "app.config.oauth_config.OAUTH_INTEGRATIONS",
            [unavailable],
        ):
            result = await get_all_integrations_status("user123")

        assert result["disabled_integration"] is False

    async def test_integration_connected_in_postgres(
        self,
        mock_user_integration_repo,
        mock_composio_service,
    ):
        """If user_integrations has status='connected', result should be True."""
        mock_user_integration_repo.list_for_user = AsyncMock(
            return_value=[_ui_doc("notion", IntegrationStatus.CONNECTED)]
        )

        integration = MagicMock()
        integration.id = "notion"
        integration.available = True
        integration.managed_by = "composio"
        integration.provider = "notion"
        integration.composio_config = MagicMock()

        with patch(
            "app.config.oauth_config.OAUTH_INTEGRATIONS",
            [integration],
        ):
            result = await get_all_integrations_status("user123")

        assert result["notion"] is True

    async def test_integration_disconnected_in_postgres(
        self,
        mock_user_integration_repo,
        mock_composio_service,
    ):
        """If user_integrations has status != 'connected', result should be False."""
        mock_user_integration_repo.list_for_user = AsyncMock(
            return_value=[_ui_doc("notion", IntegrationStatus.CREATED)]
        )

        integration = MagicMock()
        integration.id = "notion"
        integration.available = True
        integration.managed_by = "composio"
        integration.provider = "notion"
        integration.composio_config = MagicMock()

        with patch(
            "app.config.oauth_config.OAUTH_INTEGRATIONS",
            [integration],
        ):
            result = await get_all_integrations_status("user123")

        assert result["notion"] is False

    async def test_a_created_row_the_provider_confirms_heals_to_connected(
        self,
        mock_user_integration_repo,
        mock_composio_service,
    ):
        """A lost OAuth callback leaves created; the provider check heals the read."""
        mock_user_integration_repo.list_for_user = AsyncMock(
            return_value=[_ui_doc("notion", IntegrationStatus.CREATED)]
        )
        mock_composio_service.check_connection_status = AsyncMock(return_value={"notion": True})

        integration = MagicMock()
        integration.id = "notion"
        integration.available = True
        integration.managed_by = "composio"
        integration.provider = "notion"
        integration.composio_config = MagicMock()

        with patch(
            "app.config.oauth_config.OAUTH_INTEGRATIONS",
            [integration],
        ):
            result = await get_all_integrations_status("user123")

        assert result["notion"] is True

    @pytest.mark.regression
    async def test_connected_auth_mcp_without_recoverable_credentials_is_reconciled(
        self,
        mock_user_integration_repo,
        mock_composio_service,
    ) -> None:
        mock_user_integration_repo.list_for_user = AsyncMock(
            return_value=[_ui_doc("posthog", IntegrationStatus.CONNECTED)]
        )
        token_store = MagicMock()
        token_store.are_connected = AsyncMock(return_value={"posthog": False})
        integration = MagicMock()
        integration.id = "posthog"
        integration.available = True
        integration.managed_by = "mcp"
        integration.provider = "posthog"
        integration.mcp_config = MagicMock(requires_auth=True)

        with (
            patch(
                "app.config.oauth_config.OAUTH_INTEGRATIONS",
                [integration],
            ),
            patch(
                "app.services.integrations.integration_status.MCPTokenStore",
                return_value=token_store,
            ) as token_store_class,
        ):
            result = await get_all_integrations_status("user123")

        assert result["posthog"] is False
        token_store_class.assert_called_once_with("user123")
        token_store.are_connected.assert_awaited_once_with(["posthog"])
        mock_user_integration_repo.list_for_user.assert_awaited_once_with("user123")

    async def test_connected_auth_mcp_with_valid_credentials_remains_connected(
        self,
        mock_user_integration_repo,
        mock_composio_service,
    ) -> None:
        mock_user_integration_repo.list_for_user = AsyncMock(
            return_value=[_ui_doc("posthog", IntegrationStatus.CONNECTED)]
        )
        token_store = MagicMock()
        token_store.are_connected = AsyncMock(return_value={"posthog": True})
        integration = MagicMock()
        integration.id = "posthog"
        integration.available = True
        integration.managed_by = "mcp"
        integration.provider = "posthog"
        integration.mcp_config = MagicMock(requires_auth=True)

        with (
            patch(
                "app.config.oauth_config.OAUTH_INTEGRATIONS",
                [integration],
            ),
            patch(
                "app.services.integrations.integration_status.MCPTokenStore",
                return_value=token_store,
            ) as token_store_class,
        ):
            result = await get_all_integrations_status("user123")

        assert result["posthog"] is True
        token_store_class.assert_called_once_with("user123")

    async def test_status_read_is_side_effect_free_when_stale(
        self,
        mock_user_integration_repo,
        mock_composio_service,
    ) -> None:
        """GET paths overlay stale credentials without writing Postgres."""
        mock_user_integration_repo.list_for_user = AsyncMock(
            return_value=[_ui_doc("posthog", IntegrationStatus.CONNECTED)]
        )
        token_store = MagicMock()
        token_store.are_connected = AsyncMock(return_value={"posthog": False})
        integration = MagicMock()
        integration.id = "posthog"
        integration.available = True
        integration.managed_by = "mcp"
        integration.provider = "posthog"
        integration.mcp_config = MagicMock(requires_auth=True)

        with (
            patch(
                "app.config.oauth_config.OAUTH_INTEGRATIONS",
                [integration],
            ),
            patch(
                "app.services.integrations.integration_status.MCPTokenStore",
                return_value=token_store,
            ),
        ):
            result = await get_all_integrations_status("user123")

        assert result["posthog"] is False
        mock_user_integration_repo.set_status.assert_not_called()

    async def test_custom_auth_mcp_with_dead_credential_reads_disconnected(
        self,
        mock_user_integration_repo,
        mock_composio_service,
        mock_integration_repo,
    ) -> None:
        mock_user_integration_repo.list_for_user = AsyncMock(
            return_value=[_ui_doc("custom-uuid", IntegrationStatus.CONNECTED)]
        )
        token_store = MagicMock()
        token_store.are_connected = AsyncMock(return_value={"custom-uuid": False})
        custom_doc = MagicMock()
        custom_doc.integration_id = "custom-uuid"
        custom_doc.managed_by = "mcp"
        custom_doc.requires_auth = True

        with (
            patch(
                "app.config.oauth_config.OAUTH_INTEGRATIONS",
                [],
            ),
            patch(
                "app.services.integrations.integration_status.MCPTokenStore",
                return_value=token_store,
            ) as token_store_class,
        ):
            mock_integration_repo.find_by_ids = AsyncMock(return_value=[custom_doc])
            result = await get_all_integrations_status("user123")

        assert result["custom-uuid"] is False
        token_store_class.assert_called_once_with("user123")
        token_store.are_connected.assert_awaited_once_with(["custom-uuid"])
        mock_integration_repo.find_by_ids.assert_awaited_once_with(["custom-uuid"])

    async def test_custom_auth_mcp_with_usable_credential_stays_connected(
        self,
        mock_user_integration_repo,
        mock_composio_service,
        mock_integration_repo,
    ) -> None:
        mock_user_integration_repo.list_for_user = AsyncMock(
            return_value=[_ui_doc("custom-uuid", IntegrationStatus.CONNECTED)]
        )
        token_store = MagicMock()
        token_store.are_connected = AsyncMock(return_value={"custom-uuid": True})
        custom_doc = MagicMock()
        custom_doc.integration_id = "custom-uuid"
        custom_doc.managed_by = "mcp"
        custom_doc.requires_auth = True

        with (
            patch(
                "app.config.oauth_config.OAUTH_INTEGRATIONS",
                [],
            ),
            patch(
                "app.services.integrations.integration_status.MCPTokenStore",
                return_value=token_store,
            ),
        ):
            mock_integration_repo.find_by_ids = AsyncMock(return_value=[custom_doc])
            result = await get_all_integrations_status("user123")

        assert result["custom-uuid"] is True
        mock_integration_repo.find_by_ids.assert_awaited_once_with(["custom-uuid"])

    async def test_mcp_integration_not_in_postgres_returns_false(
        self,
        mock_user_integration_repo,
        mock_composio_service,
    ):
        """MCP integrations not in Postgres should return False."""
        integration = MagicMock()
        integration.id = "deepwiki"
        integration.available = True
        integration.managed_by = "mcp"
        integration.provider = "deepwiki"

        with patch(
            "app.config.oauth_config.OAUTH_INTEGRATIONS",
            [integration],
        ):
            result = await get_all_integrations_status("user123")

        assert result["deepwiki"] is False

    async def test_composio_integration_falls_back_to_composio_check(
        self,
        mock_user_integration_repo,
        mock_composio_service,
    ):
        """Composio integrations not in Postgres should query Composio service."""
        mock_composio_service.check_connection_status = AsyncMock(return_value={"twitter": True})

        integration = MagicMock()
        integration.id = "twitter"
        integration.available = True
        integration.managed_by = "composio"
        integration.provider = "twitter"

        with patch(
            "app.config.oauth_config.OAUTH_INTEGRATIONS",
            [integration],
        ):
            result = await get_all_integrations_status("user123")

        assert result["twitter"] is True
        # Batched by provider, for this user.
        mock_composio_service.check_connection_status.assert_awaited_once_with(
            ["twitter"], "user123"
        )
        mock_user_integration_repo.list_for_user.assert_awaited_once_with("user123")

    async def test_a_provider_composio_does_not_report_is_not_connected(
        self,
        mock_user_integration_repo,
        mock_composio_service,
    ):
        """A provider missing from the batch answer reads as not connected, never as unknown."""
        mock_composio_service.check_connection_status = AsyncMock(return_value={})

        integration = MagicMock()
        integration.id = "twitter"
        integration.available = True
        integration.managed_by = "composio"
        integration.provider = "twitter"

        with patch(
            "app.config.oauth_config.OAUTH_INTEGRATIONS",
            [integration],
        ):
            result = await get_all_integrations_status("user123")

        assert result == {"twitter": False}

    async def test_composio_batch_check_failure_returns_false(
        self,
        mock_user_integration_repo,
        mock_composio_service,
    ):
        """If Composio batch check raises, all Composio integrations are False."""
        mock_composio_service.check_connection_status = AsyncMock(
            side_effect=Exception("Composio API error")
        )

        integration = MagicMock()
        integration.id = "twitter"
        integration.available = True
        integration.managed_by = "composio"
        integration.provider = "twitter"

        with (
            patch(
                "app.config.oauth_config.OAUTH_INTEGRATIONS",
                [integration],
            ),
            patch("app.services.integrations.integration_status.log") as log,
        ):
            result = await get_all_integrations_status("user123")

        assert result["twitter"] is False
        log.error.assert_called_once_with(
            f"{LogTag.OAUTH} Error batch checking Composio integrations",
            error="Composio API error",
            error_type="Exception",
            user_id="user123",
        )
        log.set.assert_called_once_with(oauth=OAuthContext(operation="status"), result_count=1)

    async def test_an_instance_without_composio_reads_not_connected_without_an_error(
        self,
        mock_user_integration_repo,
    ):
        """A self-host with no Composio key is a normal state, not a failed check."""
        integration = MagicMock()
        integration.id = "twitter"
        integration.available = True
        integration.managed_by = "composio"
        integration.provider = "twitter"

        with (
            patch(
                "app.services.integrations.integration_status.get_composio_service",
                side_effect=ProviderNotConfiguredError("Composio is not configured"),
            ),
            patch(
                "app.config.oauth_config.OAUTH_INTEGRATIONS",
                [integration],
            ),
            patch("app.services.integrations.integration_status.log") as log,
        ):
            result = await get_all_integrations_status("user123")

        assert result == {"twitter": False}
        log.error.assert_not_called()

    async def test_custom_integrations_in_postgres_included(
        self,
        mock_user_integration_repo,
        mock_composio_service,
        mock_integration_repo,
    ):
        """Custom integrations in Postgres not in OAUTH_INTEGRATIONS are still included."""
        mock_user_integration_repo.list_for_user = AsyncMock(
            return_value=[_ui_doc("custom_tool", IntegrationStatus.CONNECTED)]
        )

        with patch(
            "app.config.oauth_config.OAUTH_INTEGRATIONS",
            [],
        ):
            result = await get_all_integrations_status("user123")

        assert result["custom_tool"] is True
        mock_integration_repo.find_by_ids.assert_awaited_once_with(["custom_tool"])

    async def test_mixed_integrations(
        self,
        mock_user_integration_repo,
        mock_composio_service,
    ):
        """Test a mix of connected, disconnected, and unavailable integrations."""
        mock_user_integration_repo.list_for_user = AsyncMock(
            return_value=[_ui_doc("notion", IntegrationStatus.CONNECTED)]
        )

        # Composio returns twitter as connected
        mock_composio_service.check_connection_status = AsyncMock(return_value={"slack": False})

        notion = MagicMock()
        notion.id = "notion"
        notion.available = True
        notion.managed_by = "composio"
        notion.provider = "notion"

        slack = MagicMock()
        slack.id = "slack"
        slack.available = True
        slack.managed_by = "composio"
        slack.provider = "slack"

        disabled = MagicMock()
        disabled.id = "disabled"
        disabled.available = False
        disabled.managed_by = "composio"
        disabled.provider = "disabled"

        mcp_int = MagicMock()
        mcp_int.id = "deepwiki"
        mcp_int.available = True
        mcp_int.managed_by = "mcp"

        with patch(
            "app.config.oauth_config.OAUTH_INTEGRATIONS",
            [notion, slack, disabled, mcp_int],
        ):
            result = await get_all_integrations_status("user123")

        assert result["notion"] is True
        assert result["slack"] is False
        assert result["disabled"] is False
        assert result["deepwiki"] is False


# ---------------------------------------------------------------------------
# check_integration_status
# ---------------------------------------------------------------------------


async def test_a_connector_whose_spec_changed_since_it_was_connected_is_not_connected(
    mock_user_integration_repo: MagicMock,
    mock_integration_repo: MagicMock,
    mock_composio_service: AsyncMock,
) -> None:
    """Reported connected, its card shows no form, so the user has no way to approve the new spec."""
    approved, changed = make_connector_spec("cli"), make_connector_spec("cli", capability="More")
    records = [
        _ui_doc(connector_id, IntegrationStatus.CONNECTED).model_copy(
            update={"approved_connector": approval_of(approved, publisher_id="user123")}
        )
        for connector_id in ("same", "changed")
    ]
    mock_user_integration_repo.list_for_user.return_value = records
    mock_integration_repo.find_by_ids.return_value = [
        make_connector_doc("same", "user123", approved),
        make_connector_doc("changed", "user123", changed),
    ]
    with (
        patch(f"{_LISTING}.user_integration_repository") as listing,
        patch(f"{_LISTING}.user_repository.find_by_ids", AsyncMock(return_value=[])),
    ):
        listing.list_for_user_newest_first = AsyncMock(return_value=records)
        status = await get_all_integrations_status("user123")

    assert (status["same"], status["changed"]) == (True, False)
    listing.list_for_user_newest_first.assert_awaited_once_with("user123")
