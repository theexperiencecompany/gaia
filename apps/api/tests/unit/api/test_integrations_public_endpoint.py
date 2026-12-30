"""Tests for app/api/v1/endpoints/integrations/public.py."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, call, patch

from httpx import AsyncClient
import pytest

from app.config.oauth_config import MCP_DIRECTORY
from app.constants.auth import MOBILE_CONNECT_RETURN_PATH
from app.constants.integrations import IntegrationStatus
from app.constants.public_pages import PublicPageDomain
from app.db.repositories.integrations import integration_repository
from app.helpers.integration_helpers import ParsedIntegrationSlug
from app.models.integration_models import (
    Integration,
    IntegrationWithCreator,
    PublicIntegrationSearchHit,
    StoredIntegrationTool,
    UserIntegrationDocument,
)
from app.models.mcp_config import ComposioConfig, MCPConfig
from app.models.oauth_models import IntegrationContent
from app.models.workflow_models import PublicWorkflowRow
from app.schemas.integrations.responses import ConnectIntegrationResponse, WrittenPage
from app.services.integrations import addable_apps
from app.services.public_pages import invalidate_public_pages
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnected
from tests.conftest import FAKE_USER
from tests.connector_factories import make_connector_doc, make_connector_spec
from tests.factories import make_oauth_integration

# Base URL for integration public endpoints
# routes.py: prefix="/integrations", public.py router has no extra prefix
# public.py: @router.get("/public/{identifier}"), @router.post("/public/{integration_id}/add"), @router.get("/search")
BASE = "/api/v1/integrations"

_PUBLIC = "app.api.v1.endpoints.integrations.public"
_ADDABLE = "app.services.integrations.addable_apps"
_RELATED = "app.services.workflow.related_workflows"
_RESOLVER_REPO = "app.services.integrations.integration_resolver.integration_repository"
_MCP_URL = "https://mcp.example.com/mcp"
_NO_SLUG = ParsedIntegrationSlug(name_part="bad-slug", category=None, shortid=None)
_LEGACY_SLUG = ParsedIntegrationSlug(name_part="legacy", category=None, shortid="abc123")


def _with_creator(integration_id: str, name: str, **overrides: object) -> IntegrationWithCreator:
    data: dict[str, object] = {
        "integration_id": integration_id,
        "name": name,
        "description": "",
        "category": "custom",
        "managed_by": "mcp",
        "source": "custom",
        "is_public": True,
    }
    data.update(overrides)
    return IntegrationWithCreator.model_validate(data)


# ---------------------------------------------------------------------------
# GET /integrations/public/{identifier}
# ---------------------------------------------------------------------------


# Answers are cached: a real Redis would hand one test what the test before it saved.
pytestmark = pytest.mark.usefixtures("fake_redis")

PAGE = IntegrationContent(headline="Flights found for you", intro="It finds flights.")


@pytest.fixture
def written_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every platform app has a page written for it."""
    monkeypatch.setattr(integration_repository, "page_content", AsyncMock(return_value=PAGE))


@pytest.mark.usefixtures("written_page", "no_composio_apps")
class TestGetPublicIntegration:
    """Tests for GET /integrations/public/{identifier}."""

    async def test_an_app_beyond_the_catalog_has_a_page_after_published_ones(
        self, client: AsyncClient
    ) -> None:
        server = MCP_DIRECTORY[0]
        with (
            patch(f"{_PUBLIC}.integration_repository") as repo,
        ):
            repo.get_tools = AsyncMock(return_value=[])
            repo.get_public_by_slug = AsyncMock(return_value=None)
            repo.get_public_by_id_prefix = AsyncMock(return_value=None)
            repo.page_content = AsyncMock(return_value=PAGE)
            resp = await client.get(f"{BASE}/public/{server.id}")

        page = resp.json()
        assert (resp.status_code, page["name"], page["iconUrl"], page["origin"]) == (
            200,
            server.name,
            server.icon_url,
            "directory",
        )
        assert page["content"]["headline"] == PAGE.headline
        assert (page["source"], page["authType"]) == ("platform", "oauth")
        assert (page["tools"], page["toolCount"]) == ([], 0)
        repo.get_public_by_slug.assert_awaited_once_with(server.id)

    async def test_an_app_someone_has_connected_shows_its_tools(self, client: AsyncClient) -> None:
        server = MCP_DIRECTORY[0]
        tool = StoredIntegrationTool(name="find_flights", description="Find flights")
        with (
            patch(f"{_PUBLIC}.integration_repository") as repo,
            patch(f"{_PUBLIC}.log") as log,
        ):
            repo.get_public_by_slug = AsyncMock(return_value=None)
            repo.get_public_by_id_prefix = AsyncMock(return_value=None)
            repo.page_content = AsyncMock(return_value=PAGE)
            repo.get_tools = AsyncMock(return_value=[tool])
            page = (await client.get(f"{BASE}/public/{server.id}")).json()

        assert page["toolCount"] == 1
        assert [(t["name"], t["description"]) for t in page["tools"]] == [
            ("find_flights", "Find flights")
        ]
        assert log.set.call_args_list[-1] == call(integration_name=server.name, outcome="success")
        repo.get_tools.assert_awaited_once_with(server.id)
        repo.page_content.assert_awaited_once_with(server.id)

    @pytest.mark.parametrize("app_id", ["gmail", MCP_DIRECTORY[0].id])
    async def test_a_page_links_the_apps_that_do_a_similar_job_to_its_own(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch, app_id: str
    ) -> None:
        monkeypatch.setattr(addable_apps, "similar_app_ids", lambda: {app_id: ("slack",)})
        with (
            patch.object(integration_repository, "get_tools", AsyncMock(return_value=[])),
            patch.object(
                integration_repository, "get_public_by_slug", AsyncMock(return_value=None)
            ),
        ):
            page = (await client.get(f"{BASE}/public/{app_id}")).json()

        assert [(app["slug"], app["name"]) for app in page["similar"]] == [("slack", "Slack")]

    @pytest.mark.parametrize("own", [None, IntegrationContent(headline="Own", intro="Its own.")])
    async def test_a_built_in_app_shows_its_own_page_else_the_written_one(
        self, client: AsyncClient, own: IntegrationContent | None
    ) -> None:
        native = make_oauth_integration(
            integration_id="googlecalendar",
            managed_by="composio",
            composio_config=ComposioConfig(auth_config_id="ac_1", toolkit="GOOGLECALENDAR"),
            content=own,
        )
        with (
            patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [native]),
            patch.object(integration_repository, "get_tools", AsyncMock(return_value=[])),
            patch.object(
                integration_repository,
                "page_content",
                AsyncMock(side_effect={"googlecalendar": PAGE}.__getitem__),
            ),
        ):
            page = (await client.get(f"{BASE}/public/googlecalendar")).json()

        assert page["content"]["headline"] == (own or PAGE).headline

    @pytest.mark.asyncio
    async def test_native_integration_found(self, client: AsyncClient) -> None:
        """Return native platform integration with tools."""
        fake_native = make_oauth_integration(
            integration_id="googlecalendar",
            name="Google Calendar",
            managed_by="composio",
            composio_config=ComposioConfig(auth_config_id="ac_1", toolkit="GOOGLECALENDAR"),
        )

        with (
            patch(
                "app.config.oauth_config.OAUTH_INTEGRATIONS",
                [fake_native],
            ),
            patch.object(
                integration_repository,
                "get_tools",
                new_callable=AsyncMock,
                return_value=[
                    StoredIntegrationTool(name="create_event", description="Create event")
                ],
            ) as get_tools,
        ):
            resp = await client.get(f"{BASE}/public/googlecalendar")

        assert resp.status_code == 200
        get_tools.assert_awaited_once_with("googlecalendar")
        body = resp.json()
        assert body["tools"][0]["name"] == "create_event"
        assert body["tools"][0]["description"] == "Create event"
        assert body["integrationId"] == "googlecalendar"
        assert body["name"] == "Google Calendar"
        assert body["source"] == "platform"
        assert body["toolCount"] == 1
        assert body["authType"] == "oauth"

    @pytest.mark.parametrize(
        ("mcp_config", "auth_type"),
        [
            (MCPConfig(server_url=_MCP_URL, requires_auth=True, auth_type="bearer"), "bearer"),
            (MCPConfig(server_url=_MCP_URL, requires_auth=True), "oauth"),
            (MCPConfig(server_url=_MCP_URL), "none"),
        ],
    )
    @pytest.mark.asyncio
    async def test_native_mcp_integration_reports_its_auth(
        self, client: AsyncClient, mcp_config: MCPConfig, auth_type: str
    ) -> None:
        fake_native = make_oauth_integration(
            integration_id="mcp_tool", managed_by="mcp", mcp_config=mcp_config
        )

        with (
            patch(
                "app.config.oauth_config.OAUTH_INTEGRATIONS",
                [fake_native],
            ),
            patch.object(
                integration_repository,
                "get_tools",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            resp = await client.get(f"{BASE}/public/mcp_tool")

        assert resp.status_code == 200
        assert resp.json()["authType"] == auth_type

    @pytest.mark.asyncio
    async def test_a_native_connector_carries_what_its_connect_form_asks_for(
        self, client: AsyncClient
    ) -> None:
        spec = make_connector_spec("cli")
        native = make_oauth_integration(
            integration_id="gh-cli", managed_by="connector", connector_config=spec
        )

        with (
            patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [native]),
            patch.object(integration_repository, "get_tools", AsyncMock(return_value=[])),
        ):
            resp = await client.get(f"{BASE}/public/gh-cli")

        body = resp.json()
        assert [method["kind"] for method in body["connectMethods"]] == ["key"]
        assert body["connector"]["allowedHosts"] == spec.allowed_hosts
        # GAIA vouches for its own, so the card names no command.
        assert body["connector"]["command"] is None

    @pytest.mark.asyncio
    async def test_native_internal_integration_skipped(self, client: AsyncClient) -> None:
        """Internal integrations are not returned as native matches."""
        fake_native = MagicMock()
        fake_native.id = "internal_tool"
        fake_native.managed_by = "internal"

        with (
            patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [fake_native]),
            patch(f"{_PUBLIC}.integration_repository") as mock_repo,
            patch(f"{_PUBLIC}.parse_integration_slug", return_value=_NO_SLUG),
        ):
            mock_repo.get_public_by_slug = AsyncMock(return_value=None)
            resp = await client.get(f"{BASE}/public/internal_tool")

        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_slug_lookup_found(self, client: AsyncClient) -> None:
        """Return integration found via slug lookup."""
        integration = _with_creator(
            "abc123", "My Tool", slug="my-tool", description="A tool", clone_count=5
        )

        with (
            patch("app.config.oauth_config.OAUTH_INTEGRATIONS", []),
            patch(f"{_PUBLIC}.integration_repository") as mock_repo,
        ):
            mock_repo.get_public_by_slug = AsyncMock(return_value=integration)
            with patch(f"{_PUBLIC}.log") as mock_log:
                resp = await client.get(f"{BASE}/public/my-tool")

        assert resp.status_code == 200
        mock_log.set.assert_any_call(integration_name="My Tool")
        body = resp.json()
        assert body["name"] == "My Tool"
        assert body["slug"] == "my-tool"
        assert body["cloneCount"] == 5

    @pytest.mark.asyncio
    async def test_legacy_hash_fallback(self, client: AsyncClient) -> None:
        """Falls back to legacy hash-based lookup when slug lookup returns nothing."""
        integration = _with_creator("abc123", "Legacy Tool")

        with (
            patch("app.config.oauth_config.OAUTH_INTEGRATIONS", []),
            patch(f"{_PUBLIC}.integration_repository") as mock_repo,
            patch(f"{_PUBLIC}.parse_integration_slug", return_value=_LEGACY_SLUG),
        ):
            mock_repo.get_public_by_slug = AsyncMock(return_value=None)
            mock_repo.get_public_by_id_prefix = AsyncMock(return_value=integration)
            resp = await client.get(f"{BASE}/public/legacy-abc123")

        assert resp.status_code == 200
        assert resp.json()["name"] == "Legacy Tool"

    @pytest.mark.asyncio
    async def test_not_found(self, client: AsyncClient) -> None:
        """Return 404 when no integration matches."""
        with (
            patch("app.config.oauth_config.OAUTH_INTEGRATIONS", []),
            patch(f"{_PUBLIC}.integration_repository") as mock_repo,
            patch(f"{_PUBLIC}.parse_integration_slug", return_value=_NO_SLUG),
        ):
            mock_repo.get_public_by_slug = AsyncMock(return_value=None)
            resp = await client.get(f"{BASE}/public/nonexistent")

        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_unexpected_error_returns_500(self, client: AsyncClient) -> None:
        """Unexpected exception maps to 500."""
        with (
            patch("app.config.oauth_config.OAUTH_INTEGRATIONS", new=[]),
            patch(f"{_PUBLIC}.integration_repository") as mock_repo,
        ):
            mock_repo.get_public_by_slug = AsyncMock(side_effect=TypeError("boom"))
            resp = await client.get(f"{BASE}/public/bad")

        assert resp.status_code == 500
        assert "Failed to fetch integration" in resp.json()["message"]


# ---------------------------------------------------------------------------
# POST /integrations/public/{integration_id}/add
# ---------------------------------------------------------------------------


class TestAddPublicIntegration:
    """Tests for POST /integrations/public/{integration_id}/add."""

    @pytest.mark.asyncio
    async def test_integration_not_found(self, client: AsyncClient) -> None:
        with patch("app.api.v1.endpoints.integrations.public.integration_repository") as mock_repo:
            mock_repo.get_public = AsyncMock(return_value=None)
            resp = await client.post(
                f"{BASE}/public/unknown/add",
                json={"redirect_path": "/integrations"},
            )
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_an_integration_deleted_while_being_added_is_not_found(
        self, client: AsyncClient
    ) -> None:
        listed = Integration.model_validate(
            {
                "integration_id": "gone1",
                "name": "Gone",
                "description": "",
                "category": "custom",
                "managed_by": "mcp",
                "source": "custom",
                "is_public": True,
            }
        )
        with (
            patch("app.api.v1.endpoints.integrations.public.integration_repository") as mock_repo,
            patch(_RESOLVER_REPO) as mock_resolver_repo,
            patch(
                "app.api.v1.endpoints.integrations.public.user_integration_repository"
            ) as mock_user_coll,
            patch(
                "app.api.v1.endpoints.integrations.public.add_user_integration",
                new_callable=AsyncMock,
            ),
            patch(
                "app.services.integrations.integration_connection_service.connect_mcp_integration",
                new_callable=AsyncMock,
            ) as mock_connect,
        ):
            mock_repo.get_public = AsyncMock(return_value=listed)
            mock_repo.increment_clone_count = AsyncMock()
            mock_resolver_repo.get_custom = AsyncMock(return_value=None)
            mock_user_coll.get_for_user = AsyncMock(return_value=None)

            resp = await client.post(f"{BASE}/public/gone1/add", json={})

        assert resp.status_code == 404
        assert resp.json() == {"message": "Integration not found"}
        mock_connect.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_already_connected(self, client: AsyncClient) -> None:
        original_doc = {
            "integration_id": "integ1",
            "name": "Integ",
            "is_public": True,
            "mcp_config": None,
        }
        existing = UserIntegrationDocument(
            user_id="u1", integration_id="integ1", status=IntegrationStatus.CONNECTED
        )

        with (
            patch("app.api.v1.endpoints.integrations.public.integration_repository") as mock_repo,
            patch(_RESOLVER_REPO) as mock_resolver_repo,
            patch(
                "app.api.v1.endpoints.integrations.public.user_integration_repository"
            ) as mock_user_coll,
        ):
            mock_repo.get_public = mock_resolver_repo.get_custom = AsyncMock(
                return_value=Integration.model_validate(
                    {
                        **original_doc,
                        "managed_by": "mcp",
                        "description": "",
                        "category": "custom",
                        "source": "custom",
                    }
                )
            )
            mock_user_coll.get_for_user = AsyncMock(return_value=existing)

            resp = await client.post(
                f"{BASE}/public/integ1/add",
                json={"redirect_path": "/integrations"},
            )

        assert resp.status_code == 200
        assert resp.json()["status"] == "connected"
        assert "already connected" in resp.json()["message"]

    @pytest.mark.asyncio
    async def test_bearer_required(self, client: AsyncClient) -> None:
        """When auth_type is bearer but no token provided, return error status."""
        original_doc = {
            "integration_id": "integ2",
            "name": "Bearer Integ",
            "is_public": True,
            "mcp_config": {
                "server_url": "https://example.com",
                "requires_auth": True,
                "auth_type": "bearer",
            },
        }

        with (
            patch("app.api.v1.endpoints.integrations.public.integration_repository") as mock_repo,
            patch(_RESOLVER_REPO) as mock_resolver_repo,
            patch(
                "app.api.v1.endpoints.integrations.public.user_integration_repository"
            ) as mock_user_coll,
            patch(
                "app.api.v1.endpoints.integrations.public.add_user_integration",
                new_callable=AsyncMock,
            ),
        ):
            mock_repo.get_public = mock_resolver_repo.get_custom = AsyncMock(
                return_value=Integration.model_validate(
                    {
                        **original_doc,
                        "managed_by": "mcp",
                        "description": "",
                        "category": "custom",
                        "source": "custom",
                    }
                )
            )
            mock_user_coll.get_for_user = AsyncMock(return_value=None)

            resp = await client.post(
                f"{BASE}/public/integ2/add",
                json={"redirect_path": "/integrations"},
            )

        assert resp.status_code == 200
        assert resp.json()["status"] == "error"
        assert resp.json()["error"] == "bearer_required"

    @pytest.mark.parametrize(
        ("return_to", "ends_at", "through_link"),
        [("phone", MOBILE_CONNECT_RETURN_PATH, False), ("desktop", "/integrations", True)],
    )
    @pytest.mark.asyncio
    async def test_successful_add_new_integration(
        self, client: AsyncClient, return_to: str, ends_at: str, through_link: bool
    ) -> None:
        """New integration is added, clone count incremented, and connected."""
        original_doc = {
            "integration_id": "integ3",
            "name": "New Integ",
            "is_public": True,
            "mcp_config": {"server_url": "https://mcp.example.com"},
        }

        connect_result = MagicMock()
        connect_result.status = "connected"
        connect_result.redirect_url = None
        connect_result.tools_count = 5
        connect_result.message = "Done"
        connect_result.error = None

        with (
            patch("app.api.v1.endpoints.integrations.public.integration_repository") as mock_repo,
            patch(_RESOLVER_REPO) as mock_resolver_repo,
            patch(
                "app.api.v1.endpoints.integrations.public.user_integration_repository"
            ) as mock_user_coll,
            patch(
                "app.api.v1.endpoints.integrations.public.add_user_integration",
                new_callable=AsyncMock,
            ),
            patch(
                "app.services.integrations.integration_connection_service.connect_mcp_integration",
                new_callable=AsyncMock,
                return_value=connect_result,
            ) as mock_connect,
            patch("app.api.v1.endpoints.integrations.public.capture") as mock_capture,
        ):
            mock_repo.get_public = mock_resolver_repo.get_custom = AsyncMock(
                return_value=Integration.model_validate(
                    {
                        **original_doc,
                        "managed_by": "mcp",
                        "description": "",
                        "category": "custom",
                        "source": "custom",
                    }
                )
            )
            mock_user_coll.get_for_user = AsyncMock(return_value=None)

            resp = await client.post(
                f"{BASE}/public/integ3/add",
                json={"return_to": return_to, "bearer_token": "tok-1"},
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "connected"
        assert body["toolsCount"] == 5
        mock_connect.assert_awaited_once_with(
            user_id=FAKE_USER.user_id,
            integration_id="integ3",
            integration_name="New Integ",
            requires_auth=False,
            redirect_path=ends_at,
            server_url="https://mcp.example.com",
            is_platform=False,
            bearer_token="tok-1",
            through_link=through_link,
        )
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id),
            IntegrationConnected(integration_id="integ3", source="marketplace"),
        )

    @pytest.mark.asyncio
    async def test_re_attempt_connection(self, client: AsyncClient) -> None:
        """Existing non-connected integration re-attempts connection."""
        original_doc = {
            "integration_id": "integ4",
            "name": "Retry Integ",
            "is_public": True,
            "mcp_config": {"server_url": "https://mcp.example.com"},
        }
        existing = UserIntegrationDocument(
            user_id="u1", integration_id="integ4", status=IntegrationStatus.CREATED
        )

        connect_result = MagicMock()
        connect_result.status = "connected"
        connect_result.redirect_url = None
        connect_result.tools_count = 3
        connect_result.message = None
        connect_result.error = None

        with (
            patch("app.api.v1.endpoints.integrations.public.integration_repository") as mock_repo,
            patch(_RESOLVER_REPO) as mock_resolver_repo,
            patch(
                "app.api.v1.endpoints.integrations.public.user_integration_repository"
            ) as mock_user_coll,
            patch(
                "app.services.integrations.integration_connection_service.connect_mcp_integration",
                new_callable=AsyncMock,
                return_value=connect_result,
            ),
        ):
            mock_repo.get_public = mock_resolver_repo.get_custom = AsyncMock(
                return_value=Integration.model_validate(
                    {
                        **original_doc,
                        "managed_by": "mcp",
                        "description": "",
                        "category": "custom",
                        "source": "custom",
                    }
                )
            )
            mock_user_coll.get_for_user = AsyncMock(return_value=existing)

            resp = await client.post(
                f"{BASE}/public/integ4/add",
                json={"redirect_path": "/integrations"},
            )

        assert resp.status_code == 200
        assert resp.json()["status"] == "connected"
        assert resp.json()["message"] == "Integration added successfully"

    @pytest.mark.asyncio
    async def test_add_user_integration_value_error_suppressed(self, client: AsyncClient) -> None:
        """ValueError from add_user_integration is suppressed (duplicate)."""
        original_doc = {
            "integration_id": "integ5",
            "name": "Dup Integ",
            "is_public": True,
            "mcp_config": None,
        }

        connect_result = MagicMock()
        connect_result.status = "connected"
        connect_result.redirect_url = None
        connect_result.tools_count = 0
        connect_result.message = "ok"
        connect_result.error = None

        with (
            patch("app.api.v1.endpoints.integrations.public.integration_repository") as mock_repo,
            patch(_RESOLVER_REPO) as mock_resolver_repo,
            patch(
                "app.api.v1.endpoints.integrations.public.user_integration_repository"
            ) as mock_user_coll,
            patch(
                "app.api.v1.endpoints.integrations.public.add_user_integration",
                new_callable=AsyncMock,
                side_effect=ValueError("duplicate"),
            ),
            patch(
                "app.services.integrations.integration_connection_service.connect_mcp_integration",
                new_callable=AsyncMock,
                return_value=connect_result,
            ),
        ):
            mock_repo.get_public = mock_resolver_repo.get_custom = AsyncMock(
                return_value=Integration.model_validate(
                    {
                        **original_doc,
                        "managed_by": "mcp",
                        "description": "",
                        "category": "custom",
                        "source": "custom",
                    }
                )
            )
            mock_user_coll.get_for_user = AsyncMock(return_value=None)

            resp = await client.post(
                f"{BASE}/public/integ5/add",
                json={"redirect_path": "/integrations"},
            )

        assert resp.status_code == 200

    @pytest.mark.asyncio
    async def test_a_published_connector_is_verified_with_the_pasted_key(
        self, client: AsyncClient
    ) -> None:
        published = make_connector_doc("conn1", "owner", make_connector_spec("rest"), name="Resend")
        published = published.model_copy(
            update={"is_public": True, "requires_auth": True, "auth_type": "bearer"}
        )
        connected = ConnectIntegrationResponse(
            status="connected", integration_id="conn1", name="Resend", account_label="acme.io"
        )

        with (
            patch(f"{_PUBLIC}.integration_repository") as mock_repo,
            patch(_RESOLVER_REPO) as mock_resolver_repo,
            patch(f"{_PUBLIC}.user_integration_repository") as mock_user_coll,
            patch(f"{_PUBLIC}.add_user_integration", new_callable=AsyncMock),
            patch(f"{_PUBLIC}.capture") as mock_capture,
            patch(
                "app.services.integrations.integration_connection_service.connect_connector",
                new_callable=AsyncMock,
                return_value=connected,
            ) as mock_connect,
        ):
            mock_repo.get_public = mock_resolver_repo.get_custom = AsyncMock(return_value=published)
            mock_repo.increment_clone_count = AsyncMock()
            mock_user_coll.get_for_user = AsyncMock(return_value=None)
            without_key = await client.post(f"{BASE}/public/conn1/add", json={})
            mcp_token_only = await client.post(
                f"{BASE}/public/conn1/add", json={"bearer_token": "re_live_key"}
            )
            with_key = await client.post(
                f"{BASE}/public/conn1/add",
                json={"connector_fields": {"api_key": "re_live_key"}},
            )

        refused = {
            "name": "Resend",
            "status": "error",
            "error": "bearer_required",
            "message": "Credentials required for this integration",
        }
        assert {k: without_key.json().get(k) for k in refused} == refused
        assert {k: mcp_token_only.json().get(k) for k in refused} == refused
        assert with_key.json()["status"] == "connected", with_key.json()
        mock_connect.assert_awaited_once_with(
            FAKE_USER.user_id, "conn1", {"api_key": "re_live_key"}
        )
        mock_capture.assert_not_called()
        looked_up = {call.args for call in mock_resolver_repo.get_custom.await_args_list}
        assert looked_up == {("conn1",)}

    @pytest.mark.asyncio
    async def test_unexpected_error_returns_500(self, client: AsyncClient) -> None:
        with patch("app.api.v1.endpoints.integrations.public.integration_repository") as mock_repo:
            mock_repo.get_public = AsyncMock(side_effect=RuntimeError("boom"))
            resp = await client.post(
                f"{BASE}/public/bad/add",
                json={"redirect_path": "/integrations"},
            )
        assert resp.status_code == 500


# ---------------------------------------------------------------------------
# GET /integrations/search
# ---------------------------------------------------------------------------


class TestSearchIntegrations:
    """Tests for GET /integrations/search."""

    @pytest.mark.asyncio
    async def test_empty_query(self, client: AsyncClient) -> None:
        resp = await client.get(f"{BASE}/search", params={"q": ""})
        assert resp.status_code == 200
        assert resp.json()["integrations"] == []

    @pytest.mark.asyncio
    async def test_whitespace_only_query(self, client: AsyncClient) -> None:
        resp = await client.get(f"{BASE}/search", params={"q": "   "})
        assert resp.status_code == 200
        assert resp.json()["integrations"] == []

    @pytest.mark.asyncio
    async def test_no_search_results(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.integrations.public.search_public_integrations",
            new_callable=AsyncMock,
            return_value=[],
        ):
            resp = await client.get(f"{BASE}/search", params={"q": "nonexistent"})

        assert resp.status_code == 200
        assert resp.json()["integrations"] == []

    @pytest.mark.asyncio
    async def test_search_with_results(self, client: AsyncClient) -> None:
        search_results = [
            PublicIntegrationSearchHit(integration_id="id1", relevance_score=0.95),
            PublicIntegrationSearchHit(integration_id="id2", relevance_score=0.80),
        ]
        doc1 = _with_creator(
            "id1",
            "Tool A",
            description="Desc A",
            category="ai",
            clone_count=10,
            tools=[{"name": "t1"}, {"name": "t2"}],
            icon_url="https://icon.png",
        )
        doc2 = _with_creator("id2", "Tool B", description="Desc B", clone_count=0)

        with (
            patch(
                f"{_PUBLIC}.search_public_integrations",
                new_callable=AsyncMock,
                return_value=search_results,
            ) as search,
            patch(f"{_PUBLIC}.integration_repository") as mock_repo,
            patch(
                f"{_PUBLIC}.generate_integration_slug",
                side_effect=lambda name, category: f"slug-{name}-{category}",
            ),
        ):
            mock_repo.community_by_ids = AsyncMock(return_value=[doc1, doc2])
            resp = await client.get(f"{BASE}/search", params={"q": "tool"})

        assert resp.status_code == 200
        search.assert_awaited_once_with(query="tool", limit=20)
        body = resp.json()
        assert len(body["integrations"]) == 2
        assert body["integrations"][0]["name"] == "Tool A"
        assert body["integrations"][0]["toolCount"] == 2
        assert body["query"] == "tool"

    @pytest.mark.asyncio
    async def test_search_skips_missing_docs(self, client: AsyncClient) -> None:
        """When a search result has no matching doc, it's skipped."""
        search_results = [
            PublicIntegrationSearchHit(integration_id="id_missing", relevance_score=0.9),
        ]

        with (
            patch(
                f"{_PUBLIC}.search_public_integrations",
                new_callable=AsyncMock,
                return_value=search_results,
            ),
            patch(f"{_PUBLIC}.integration_repository") as mock_repo,
        ):
            mock_repo.community_by_ids = AsyncMock(return_value=[])
            resp = await client.get(f"{BASE}/search", params={"q": "missing"})

        assert resp.status_code == 200
        assert resp.json()["integrations"] == []

    @pytest.mark.asyncio
    async def test_search_unexpected_error(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.integrations.public.search_public_integrations",
            new_callable=AsyncMock,
            side_effect=RuntimeError("db down"),
        ):
            resp = await client.get(f"{BASE}/search", params={"q": "test"})

        assert resp.status_code == 500
        assert "Failed to search" in resp.json()["message"]


# ---------------------------------------------------------------------------
# GET /integrations/public/{identifier}/workflows
# ---------------------------------------------------------------------------


def _workflow_row(**overrides: object) -> PublicWorkflowRow:
    data: dict[str, object] = {
        "id": "wf_digest",
        "user_id": "creator_1",
        "created_by": "creator_1",
        "title": "Inbox digest",
        "description": "Summarise unread mail",
        "slug": "inbox-digest",
        "is_public": True,
        "prompt": "Summarise my unread mail",
        "steps": [{"id": "s1", "title": "Read inbox", "description": "d", "category": "gmail"}],
        "trigger_config": {"type": "manual"},
        "delivery": "now",
        "total_executions": 7,
        "created_at": "2026-01-02T03:04:05+00:00",
        "creator_info": {"name": "Ada"},
    }
    data.update(overrides)
    return PublicWorkflowRow.model_validate(data)


class TestGetRelatedWorkflows:
    """Tests for GET /integrations/public/{identifier}/workflows."""

    @pytest.mark.asyncio
    async def test_rows_are_rendered_as_marketplace_cards_with_the_total(
        self, client: AsyncClient
    ) -> None:
        with patch(f"{_RELATED}.workflow_repository") as mock_repo:
            mock_repo.public_step_categories = AsyncMock(return_value=["Gmail_Send"])
            mock_repo.find_public_by_step_category = AsyncMock(return_value=[_workflow_row()])
            mock_repo.count_public_by_step_category = AsyncMock(return_value=3)
            resp = await client.get(f"{BASE}/public/gmail/workflows")

        assert resp.status_code == 200
        assert resp.json() == {
            "workflows": [
                {
                    "id": "wf_digest",
                    "title": "Inbox digest",
                    "description": "Summarise unread mail",
                    "slug": "inbox-digest",
                    "prompt": "Summarise my unread mail",
                    "icon": None,
                    "icon_color": None,
                    "system_workflow_key": None,
                    "source_integration": None,
                    "trigger_config": None,
                    "steps": [
                        {"id": "s1", "title": "Read inbox", "description": "d", "category": "gmail"}
                    ],
                    "created_at": "2026-01-02T03:04:05Z",
                    "creator": {"id": None, "name": "Ada", "avatar": None},
                    "categories": None,
                    "total_executions": 7,
                }
            ],
            "total": 3,
        }

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("asked", "limit", "offset"),
        [({"limit": 500, "offset": -4}, 50, 0), ({"limit": 0, "offset": 3}, 1, 3)],
    )
    async def test_identifier_and_normalised_paging_reach_the_repository(
        self, client: AsyncClient, asked: dict[str, int], limit: int, offset: int
    ) -> None:
        with patch(f"{_RELATED}.workflow_repository") as mock_repo:
            mock_repo.public_step_categories = AsyncMock(return_value=["Gmail_Send"])
            mock_repo.find_public_by_step_category = AsyncMock(return_value=[])
            mock_repo.count_public_by_step_category = AsyncMock(return_value=0)
            resp = await client.get(f"{BASE}/public/gmail/workflows", params=asked)

        assert resp.status_code == 200
        assert resp.json() == {"workflows": [], "total": 0}
        mock_repo.find_public_by_step_category.assert_awaited_once_with(
            "gmail", limit=limit, offset=offset
        )
        mock_repo.count_public_by_step_category.assert_awaited_once_with("gmail")

    @pytest.mark.asyncio
    async def test_a_legacy_row_without_a_slug_is_backfilled_before_rendering(
        self, client: AsyncClient
    ) -> None:
        async def backfill(row: PublicWorkflowRow) -> None:
            row.slug = "inbox-digest-backfilled"

        with (
            patch(f"{_RELATED}.workflow_repository") as mock_repo,
            patch(f"{_RELATED}.ensure_public_workflow_slug", side_effect=backfill) as ensure,
        ):
            mock_repo.public_step_categories = AsyncMock(return_value=["gmail"])
            mock_repo.find_public_by_step_category = AsyncMock(
                return_value=[_workflow_row(slug=None)]
            )
            mock_repo.count_public_by_step_category = AsyncMock(return_value=1)
            resp = await client.get(f"{BASE}/public/gmail/workflows")

        assert resp.status_code == 200
        assert resp.json()["workflows"][0]["slug"] == "inbox-digest-backfilled"
        assert ensure.await_count == 1

    @pytest.mark.asyncio
    async def test_unexpected_error_returns_500(self, client: AsyncClient) -> None:
        with patch(f"{_RELATED}.workflow_repository") as mock_repo:
            mock_repo.public_step_categories = AsyncMock(return_value=["Gmail_Send"])
            mock_repo.find_public_by_step_category = AsyncMock(side_effect=RuntimeError("db down"))
            resp = await client.get(f"{BASE}/public/gmail/workflows")

        assert resp.status_code == 500
        assert "Failed to fetch related workflows" in resp.json()["message"]


@pytest.mark.regression
@pytest.mark.usefixtures("fake_redis", "no_composio_apps")
class TestMarketplacePagesSparePostgres:
    """2026-12-28: a crawl of 2,947 uncached app pages held Postgres at 100% CPU."""

    async def test_an_app_page_is_read_once_until_its_data_changes(
        self, client: AsyncClient
    ) -> None:
        server = MCP_DIRECTORY[0]
        with patch(f"{_PUBLIC}.integration_repository") as repo:
            repo.get_public_by_slug = AsyncMock(return_value=None)
            repo.get_public_by_id_prefix = AsyncMock(return_value=None)
            repo.page_content = AsyncMock(return_value=PAGE)
            repo.get_tools = AsyncMock(
                return_value=[StoredIntegrationTool(name="find", description="Find")]
            )
            first = await client.get(f"{BASE}/public/{server.id}")
            second = await client.get(f"{BASE}/public/{server.id}")
            assert repo.page_content.await_count == 1

            await invalidate_public_pages(PublicPageDomain.INTEGRATIONS)
            await client.get(f"{BASE}/public/{server.id}")

        assert first.status_code == 200
        assert second.json() == first.json()
        assert repo.page_content.await_count == 2

    async def test_the_written_page_list_is_read_once(self, client: AsyncClient) -> None:
        page = WrittenPage(
            integration_id=MCP_DIRECTORY[0].id,
            name="Hives",
            description="Bees",
            updated_at=datetime(2026, 12, 28, tzinfo=UTC),
        )
        with patch(f"{_ADDABLE}.integration_repository") as repo:
            repo.written_pages = AsyncMock(return_value=[page])
            first = await client.get(f"{BASE}/public-pages")
            second = await client.get(f"{BASE}/public-pages")

        assert first.json()["pages"][0]["integrationId"] == MCP_DIRECTORY[0].id
        assert second.json() == first.json()
        assert repo.written_pages.await_count == 1

    async def test_a_page_whose_tools_could_not_be_read_is_not_cached(
        self, client: AsyncClient
    ) -> None:
        server = MCP_DIRECTORY[0]
        with patch(f"{_PUBLIC}.integration_repository") as repo:
            repo.get_public_by_slug = AsyncMock(return_value=None)
            repo.get_public_by_id_prefix = AsyncMock(return_value=None)
            repo.page_content = AsyncMock(return_value=PAGE)
            repo.get_tools = AsyncMock(side_effect=[RuntimeError("db down"), []])
            failed = await client.get(f"{BASE}/public/{server.id}")
            recovered = await client.get(f"{BASE}/public/{server.id}")

        assert (failed.status_code, recovered.status_code) == (500, 200)

    async def test_an_app_no_public_workflow_uses_is_answered_without_the_search(
        self, client: AsyncClient
    ) -> None:
        with patch(f"{_RELATED}.workflow_repository") as repo:
            repo.public_step_categories = AsyncMock(return_value=["gmail", "slack"])
            repo.find_public_by_step_category = AsyncMock()
            repo.count_public_by_step_category = AsyncMock()
            answers = [
                (await client.get(f"{BASE}/public/{app}/workflows")).json()
                for app in ("hives", "bees")
            ]

        assert answers == [{"workflows": [], "total": 0}] * 2
        repo.find_public_by_step_category.assert_not_called()
        repo.count_public_by_step_category.assert_not_called()
        assert repo.public_step_categories.await_count == 1

    async def test_an_apps_related_workflows_are_searched_once(self, client: AsyncClient) -> None:
        with patch(f"{_RELATED}.workflow_repository") as repo:
            repo.public_step_categories = AsyncMock(return_value=["Gmail_Send"])
            repo.find_public_by_step_category = AsyncMock(return_value=[_workflow_row()])
            repo.count_public_by_step_category = AsyncMock(return_value=1)
            first = await client.get(f"{BASE}/public/gmail/workflows")
            second = await client.get(f"{BASE}/public/gmail/workflows")

        assert first.json()["total"] == 1
        assert second.json() == first.json()
        assert repo.find_public_by_step_category.await_count == 1
