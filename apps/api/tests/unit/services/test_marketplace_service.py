"""Unit tests for app/services/integrations/marketplace.py.

Covers:
- get_all_integrations: category filtering, custom integrations, tool hydration, sorting
- get_integration_details: platform, custom, not found, creator info, stored tools
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.integration_models import (
    Integration,
    IntegrationWithCreator,
    McpToolsRollupEntry,
    StoredIntegrationTool,
)
from app.models.user_models import UserDocument

MODULE = "app.services.integrations.marketplace"


def _make_oauth_integration(
    integration_id: str = "gmail",
    name: str = "Gmail",
    category: str = "communication",
    available: bool = True,
    is_featured: bool = False,
    display_priority: int = 0,
) -> MagicMock:
    """Build a mock OAuthIntegration."""
    oauth = MagicMock()
    oauth.id = integration_id
    oauth.name = name
    oauth.description = "Test integration"
    oauth.category = category
    oauth.available = available
    oauth.is_featured = is_featured
    oauth.display_priority = display_priority
    oauth.managed_by = "composio"
    oauth.mcp_config = None
    oauth.composio_config = MagicMock()
    return oauth


@pytest.fixture(autouse=True)
def _patch_log():
    with patch(f"{MODULE}.log"):
        yield


class TestGetAllIntegrations:
    @pytest.mark.asyncio
    @patch(f"{MODULE}.get_all_mcp_tools", new_callable=AsyncMock)
    @patch(f"{MODULE}.integration_repository")
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_empty_marketplace(self, mock_repo: MagicMock, mock_get_all: AsyncMock) -> None:
        mock_get_all.return_value = {}

        # Empty cursor
        mock_repo.list_public_custom = AsyncMock(return_value=[])

        from app.services.integrations.marketplace import get_all_integrations

        result = await get_all_integrations()
        assert result.total == 0
        assert result.integrations == []
        assert result.featured == []

    @pytest.mark.asyncio
    @patch(f"{MODULE}.get_all_mcp_tools", new_callable=AsyncMock)
    @patch(f"{MODULE}.integration_repository")
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS")
    async def test_platform_integrations_returned(
        self,
        mock_oauth_list: MagicMock,
        mock_repo: MagicMock,
        mock_get_all: AsyncMock,
    ) -> None:
        mock_get_all.return_value = {}

        mock_repo.list_public_custom = AsyncMock(return_value=[])

        oauth = _make_oauth_integration()
        mock_oauth_list.__iter__ = MagicMock(return_value=iter([oauth]))

        from app.services.integrations.marketplace import get_all_integrations

        result = await get_all_integrations()
        assert result.total == 1
        assert result.integrations[0].name == "Gmail"

    @pytest.mark.asyncio
    @patch(f"{MODULE}.get_all_mcp_tools", new_callable=AsyncMock)
    @patch(f"{MODULE}.integration_repository")
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS")
    async def test_unavailable_integration_excluded(
        self,
        mock_oauth_list: MagicMock,
        mock_repo: MagicMock,
        mock_get_all: AsyncMock,
    ) -> None:
        mock_get_all.return_value = {}

        mock_repo.list_public_custom = AsyncMock(return_value=[])

        oauth = _make_oauth_integration(available=False)
        mock_oauth_list.__iter__ = MagicMock(return_value=iter([oauth]))

        from app.services.integrations.marketplace import get_all_integrations

        result = await get_all_integrations()
        assert result.total == 0

    @pytest.mark.asyncio
    @patch(f"{MODULE}.get_all_mcp_tools", new_callable=AsyncMock)
    @patch(f"{MODULE}.integration_repository")
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS")
    async def test_category_filter(
        self,
        mock_oauth_list: MagicMock,
        mock_repo: MagicMock,
        mock_get_all: AsyncMock,
    ) -> None:
        mock_get_all.return_value = {}

        mock_repo.list_public_custom = AsyncMock(return_value=[])

        gmail = _make_oauth_integration("gmail", "Gmail", "communication")
        github = _make_oauth_integration("github", "GitHub", "developer")
        mock_oauth_list.__iter__ = MagicMock(return_value=iter([gmail, github]))

        from app.services.integrations.marketplace import get_all_integrations

        result = await get_all_integrations(category="developer")
        assert result.total == 1
        assert result.integrations[0].name == "GitHub"

    @pytest.mark.asyncio
    @patch(f"{MODULE}.get_all_mcp_tools", new_callable=AsyncMock)
    @patch(f"{MODULE}.integration_repository")
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS")
    async def test_tool_hydration_from_store(
        self,
        mock_oauth_list: MagicMock,
        mock_repo: MagicMock,
        mock_get_all: AsyncMock,
    ) -> None:
        mock_get_all.return_value = {
            "gmail": McpToolsRollupEntry(
                tools=[StoredIntegrationTool(name="send_email", description="Send an email")],
                name="Gmail",
            )
        }

        mock_repo.list_public_custom = AsyncMock(return_value=[])

        oauth = _make_oauth_integration("gmail", "Gmail")
        mock_oauth_list.__iter__ = MagicMock(return_value=iter([oauth]))

        from app.services.integrations.marketplace import get_all_integrations

        result = await get_all_integrations()
        assert len(result.integrations[0].tools) == 1
        assert result.integrations[0].tools[0].name == "send_email"
        assert result.integrations[0].tools[0].description == "Send an email"

    @pytest.mark.asyncio
    @patch(f"{MODULE}.get_all_mcp_tools", new_callable=AsyncMock)
    @patch(f"{MODULE}.integration_repository")
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS")
    async def test_featured_sorted(
        self,
        mock_oauth_list: MagicMock,
        mock_repo: MagicMock,
        mock_get_all: AsyncMock,
    ) -> None:
        mock_get_all.return_value = {}

        mock_repo.list_public_custom = AsyncMock(return_value=[])

        gmail = _make_oauth_integration("gmail", "Gmail", is_featured=True, display_priority=5)
        github = _make_oauth_integration("github", "GitHub", is_featured=True, display_priority=10)
        slack = _make_oauth_integration("slack", "Slack", display_priority=7)
        asana = _make_oauth_integration("asana", "Asana", display_priority=7)
        mock_oauth_list.__iter__ = MagicMock(return_value=iter([gmail, slack, github, asana]))

        from app.services.integrations.marketplace import get_all_integrations

        result = await get_all_integrations()
        # Higher priority first, then by name
        assert [i.name for i in result.featured] == ["GitHub", "Gmail"]
        assert [i.name for i in result.integrations] == ["GitHub", "Asana", "Slack", "Gmail"]

    @pytest.mark.asyncio
    @patch(f"{MODULE}.get_all_mcp_tools", new_callable=AsyncMock)
    @patch(f"{MODULE}.integration_repository")
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_exclude_custom_public(
        self, mock_repo: MagicMock, mock_get_all: AsyncMock
    ) -> None:
        mock_get_all.return_value = {}

        from app.services.integrations.marketplace import get_all_integrations

        result = await get_all_integrations(include_custom_public=False)
        # list_public_custom should NOT be called when include_custom_public=False
        # (fetch_custom_integrations returns early)
        mock_repo.list_public_custom.assert_not_called()
        assert result.total == 0


class TestPublicCustomIntegrations:
    @pytest.mark.asyncio
    @patch(f"{MODULE}.get_all_mcp_tools", new_callable=AsyncMock)
    @patch(f"{MODULE}.integration_repository")
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_each_listed_custom_integration_carries_its_own_clone_count(
        self, mock_repo: MagicMock, mock_get_all: AsyncMock
    ) -> None:
        mock_get_all.return_value = {}
        mock_repo.list_public_custom = AsyncMock(
            return_value=[
                IntegrationWithCreator(
                    integration_id=f"custom-{n}",
                    name=f"Custom {n}",
                    description="Shared",
                    category="developer",
                    managed_by="mcp",
                    is_public=True,
                    clone_count=n,
                )
                for n in (3, 8)
            ]
        )

        from app.services.integrations.marketplace import get_all_integrations

        result = await get_all_integrations(category="developer")

        mock_repo.list_public_custom.assert_awaited_once_with("developer")
        assert {i.integration_id: i.clone_count for i in result.integrations} == {
            "custom-3": 3,
            "custom-8": 8,
        }


class TestGetIntegrationDetails:
    @pytest.mark.asyncio
    @patch(f"{MODULE}.user_repository")
    @patch(f"{MODULE}.IntegrationResolver")
    @patch(f"{MODULE}.get_integration_tools", new_callable=AsyncMock)
    async def test_not_found(
        self,
        mock_get_tools: AsyncMock,
        mock_resolver: MagicMock,
        mock_users: MagicMock,
    ) -> None:
        mock_get_tools.return_value = []
        mock_resolver.resolve = AsyncMock(return_value=None)

        from app.services.integrations.marketplace import get_integration_details

        result = await get_integration_details("nonexistent")
        assert result is None

    @pytest.mark.asyncio
    @patch(f"{MODULE}.user_repository")
    @patch(f"{MODULE}.IntegrationResolver")
    @patch(f"{MODULE}.get_integration_tools", new_callable=AsyncMock)
    async def test_platform_integration(
        self,
        mock_get_tools: AsyncMock,
        mock_resolver: MagicMock,
        mock_users: MagicMock,
    ) -> None:
        mock_get_tools.return_value = []

        resolved = MagicMock()
        resolved.platform_integration = _make_oauth_integration("gmail", "Gmail")
        resolved.custom_doc = None
        mock_resolver.resolve = AsyncMock(return_value=resolved)

        from app.services.integrations.marketplace import get_integration_details

        result = await get_integration_details("gmail")
        assert result is not None
        assert result.name == "Gmail"

    @pytest.mark.asyncio
    @patch(f"{MODULE}.user_repository")
    @patch(f"{MODULE}.IntegrationResolver")
    @patch(f"{MODULE}.get_integration_tools", new_callable=AsyncMock)
    async def test_stored_tools_hydrated(
        self,
        mock_get_tools: AsyncMock,
        mock_resolver: MagicMock,
        mock_users: MagicMock,
    ) -> None:
        stored = [StoredIntegrationTool(name="tool1", description="desc1")]
        mock_get_tools.return_value = stored

        resolved = MagicMock()
        resolved.platform_integration = _make_oauth_integration("gmail", "Gmail")
        resolved.custom_doc = None
        mock_resolver.resolve = AsyncMock(return_value=resolved)

        from app.services.integrations.marketplace import get_integration_details

        result = await get_integration_details("gmail")
        assert result is not None
        assert len(result.tools) == 1
        assert result.tools[0].name == "tool1"
        assert result.tools[0].description == "desc1"

    @pytest.mark.asyncio
    @patch(f"{MODULE}.user_repository")
    @patch(f"{MODULE}.IntegrationResolver")
    @patch(f"{MODULE}.get_integration_tools", new_callable=AsyncMock)
    async def test_creator_info_populated(
        self,
        mock_get_tools: AsyncMock,
        mock_resolver: MagicMock,
        mock_users: MagicMock,
    ) -> None:
        mock_get_tools.return_value = []

        resolved = MagicMock()
        resolved.platform_integration = _make_oauth_integration("gmail", "Gmail")
        # custom_doc must be a dict with 'created_by' so the code fetches creator info
        resolved.custom_doc = {"created_by": "507f1f77bcf86cd799439011"}  # pragma: allowlist secret
        mock_resolver.resolve = AsyncMock(return_value=resolved)

        from app.services.integrations.marketplace import get_integration_details

        with patch(f"{MODULE}.IntegrationResponse.from_oauth_integration") as mock_from_oauth:
            resp = MagicMock()
            resp.tools = []
            mock_from_oauth.return_value = resp
            mock_users.get = AsyncMock(
                return_value=UserDocument(
                    email="user@example.com", name="Creator", picture="https://pic.com"
                )
            )

            result = await get_integration_details("gmail")

        assert result.creator == {"name": "Creator", "picture": "https://pic.com"}

    @pytest.mark.asyncio
    @patch(f"{MODULE}.user_repository")
    @patch(f"{MODULE}.IntegrationResolver")
    @patch(f"{MODULE}.get_integration_tools", new_callable=AsyncMock)
    async def test_resolved_no_platform_no_custom(
        self,
        mock_get_tools: AsyncMock,
        mock_resolver: MagicMock,
        mock_users: MagicMock,
    ) -> None:
        mock_get_tools.return_value = []

        resolved = MagicMock()
        resolved.platform_integration = None
        resolved.custom_doc = None
        mock_resolver.resolve = AsyncMock(return_value=resolved)

        from app.services.integrations.marketplace import get_integration_details

        result = await get_integration_details("unknown")
        assert result is None


class TestAssembleIntegrationResponse:
    def test_a_custom_document_becomes_its_response(self) -> None:
        from app.services.integrations.marketplace import assemble_integration_response

        document = Integration(
            integration_id="custom-1",
            name="Custom One",
            description="Mine",
            category="developer",
            managed_by="mcp",
        ).model_dump()

        result = assemble_integration_response(None, document, None, None)

        assert result is not None
        assert (result.integration_id, result.name, result.source) == (
            "custom-1",
            "Custom One",
            "custom",
        )

    def test_an_invalid_custom_document_is_logged_and_dropped(self) -> None:
        from app.services.integrations.marketplace import assemble_integration_response

        stub: dict[str, object] = {"integration_id": "browserbase", "tools": [{"name": "navigate"}]}

        with patch(f"{MODULE}.log") as log:
            result = assemble_integration_response(None, stub, None, None)

        assert result is None
        (call,) = log.error.call_args_list
        assert call.kwargs["error_type"] == "ValidationError"

    @pytest.mark.asyncio
    @patch(f"{MODULE}.user_repository")
    @patch(f"{MODULE}.IntegrationResolver")
    @patch(f"{MODULE}.get_integration_tools", new_callable=AsyncMock)
    async def test_a_custom_integration_without_created_by_has_no_creator(
        self, mock_get_tools: AsyncMock, mock_resolver: MagicMock, mock_users: MagicMock
    ) -> None:
        from app.services.integrations.marketplace import get_integration_details

        mock_get_tools.return_value = []
        resolved = MagicMock()
        resolved.platform_integration = None
        resolved.custom_doc = Integration(
            integration_id="custom-1",
            name="Custom One",
            description="Mine",
            category="developer",
            managed_by="mcp",
        ).model_dump()
        mock_resolver.resolve = AsyncMock(return_value=resolved)
        mock_users.get = AsyncMock()

        result = await get_integration_details("custom-1")

        assert result is not None
        assert result.creator is None
        mock_users.get.assert_not_awaited()


class TestGetIntegrationDetailsVisibility:
    """Visibility checks apply only when the caller asks for them."""

    @pytest.fixture
    def seams(self):
        with (
            patch(f"{MODULE}.user_repository"),
            patch(f"{MODULE}.IntegrationResolver") as resolver,
            patch(f"{MODULE}.get_integration_tools", new_callable=AsyncMock) as tools,
            patch(f"{MODULE}.is_integration_public") as is_public,
            patch(f"{MODULE}.can_user_access_integration", new_callable=AsyncMock) as access,
        ):
            resolved = MagicMock()
            resolved.platform_integration = _make_oauth_integration("x", "X")
            resolved.custom_doc = None
            resolved.source = "platform"
            resolver.resolve = AsyncMock(return_value=resolved)
            tools.return_value = []
            is_public.return_value = True
            access.return_value = True
            yield SimpleNamespace(
                resolved=resolved,
                tools=tools,
                is_public=is_public,
                access=access,
            )

    async def test_public_only_rejects_a_private_integration(self, seams) -> None:
        from app.services.integrations.marketplace import get_integration_details

        seams.is_public.return_value = False
        result = await get_integration_details("x", public_only=True)
        assert result is None
        seams.is_public.assert_called_once_with(seams.resolved)
        seams.tools.assert_not_awaited()

    async def test_public_only_allows_a_public_integration(self, seams) -> None:
        from app.services.integrations.marketplace import get_integration_details

        result = await get_integration_details("x", public_only=True)
        assert result is not None
        seams.tools.assert_awaited_once_with("x")

    async def test_user_id_rejects_inaccessible_integration(self, seams) -> None:
        from app.services.integrations.marketplace import get_integration_details

        seams.is_public.return_value = False
        seams.access.return_value = False
        result = await get_integration_details("x", user_id="u1")
        assert result is None
        seams.access.assert_awaited_once_with(seams.resolved, "u1")
        seams.tools.assert_not_awaited()

    async def test_user_id_allows_accessible_integration(self, seams) -> None:
        from app.services.integrations.marketplace import get_integration_details

        result = await get_integration_details("x", user_id="u1")
        assert result is not None
        seams.access.assert_awaited_once_with(seams.resolved, "u1")
        seams.tools.assert_awaited_once_with("x")

    async def test_no_user_or_public_flag_skips_visibility_checks(self, seams) -> None:
        from app.services.integrations.marketplace import get_integration_details

        seams.is_public.return_value = False
        result = await get_integration_details("x")
        assert result is not None
        seams.is_public.assert_not_called()
        seams.access.assert_not_awaited()
        seams.tools.assert_awaited_once_with("x")
