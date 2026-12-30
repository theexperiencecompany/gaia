"""Unit tests for the addable-apps routes in app/api/v1/endpoints/integrations/config.py."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, call, patch

from fastapi import FastAPI
from httpx import AsyncClient
import pytest

from app.api.v1.dependencies.oauth_dependencies import get_optional_user
from app.config.oauth_config import MCP_DIRECTORY
from app.constants.integrations import IntegrationCategory, IntegrationStatus
from app.schemas.integrations.responses import (
    AddableAppCategoriesResponse,
    AddableAppCategory,
    AddableAppsResponse,
    ConnectIntegrationResponse,
)
from app.services.composio.toolkit_enablement import AddedToolkit
from app.services.integrations.integration_resolver import ResolvedIntegration
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnectInitiated
from tests.conftest import FAKE_USER

BASE = "/api/v1/integrations/apps"
_CONFIG = "app.api.v1.endpoints.integrations.config"


def _resolved() -> ResolvedIntegration:
    return ResolvedIntegration(
        integration_id="attio",
        name="Attio",
        description="",
        category="sales",
        managed_by="composio",
        source="platform",
        requires_auth=True,
        auth_type=None,
        mcp_config=None,
        platform_integration=None,
        custom_doc=None,
    )


@pytest.fixture
def signed_in(test_app: FastAPI) -> Iterator[None]:
    """Sign the visitor in on the routes that also answer one who is not."""
    with patch.dict(test_app.dependency_overrides, {get_optional_user: lambda: FAKE_USER}):
        yield


class TestListAddableApps:
    @pytest.mark.usefixtures("signed_in")
    async def test_passes_the_search_and_paging_through(self, client: AsyncClient) -> None:
        page = AddableAppsResponse(items=[], total=0)
        with (
            patch(f"{_CONFIG}.addable_apps", AsyncMock(return_value=page)) as service,
            patch(f"{_CONFIG}.log") as log,
        ):
            resp = await client.get(
                BASE, params={"q": "crm", "category": "sales", "offset": 24, "limit": 12}
            )

        assert resp.status_code == 200
        assert resp.json() == {"items": [], "total": 0}
        service.assert_awaited_once_with(FAKE_USER.user_id, "crm", "sales", 24, 12)
        assert log.set.call_args_list == [
            call(
                operation="list_addable_apps",
                user={"id": FAKE_USER.user_id},
                addable_apps={"query_length": 3, "category": "sales", "offset": 24},
            ),
            call(result_count=0, outcome="success"),
        ]

    @pytest.mark.usefixtures("signed_in")
    async def test_everything_lists_the_apps_the_user_added_too(self, client: AsyncClient) -> None:
        page = AddableAppsResponse(items=[], total=0)
        with patch(f"{_CONFIG}.addable_apps", AsyncMock(return_value=page)) as service:
            await client.get(BASE, params={"everything": True})

        assert service.await_args is not None
        assert service.await_args.args[0] is None

    async def test_a_visitor_who_is_signed_out_is_answered(
        self, unauthed_client: AsyncClient
    ) -> None:
        page = AddableAppsResponse(items=[], total=0)
        with patch(f"{_CONFIG}.addable_apps", AsyncMock(return_value=page)) as service:
            resp = await unauthed_client.get(BASE)

        assert resp.status_code == 200
        assert service.await_args is not None
        assert service.await_args.args[0] is None

    async def test_an_unknown_category_is_refused(self, client: AsyncClient) -> None:
        resp = await client.get(BASE, params={"category": "crm"})

        assert resp.status_code == 422


class TestListAddableAppCategories:
    @pytest.mark.usefixtures("signed_in")
    async def test_answers_with_each_categorys_count_and_first_apps(
        self, client: AsyncClient
    ) -> None:
        summary = AddableAppCategoriesResponse(
            categories=[AddableAppCategory(category=IntegrationCategory.SALES, total=40, first=[])]
        )
        with (
            patch(f"{_CONFIG}.addable_app_categories", AsyncMock(return_value=summary)) as service,
            patch(f"{_CONFIG}.log") as log,
        ):
            resp = await client.get(f"{BASE}/categories")

        assert resp.status_code == 200
        assert resp.json() == {"categories": [{"category": "sales", "total": 40, "first": []}]}
        service.assert_awaited_once_with(FAKE_USER.user_id)
        assert log.set.call_args_list == [
            call(operation="list_addable_app_categories", user={"id": FAKE_USER.user_id}),
            call(result_count=1, outcome="success"),
        ]


@pytest.fixture(autouse=True)
def published_row(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Answer the published integration with the asked id: none, until a test sets one."""
    row = AsyncMock(return_value=None)
    monkeypatch.setattr(f"{_CONFIG}.integration_repository.get_public", row)
    return row


class TestConnectAddableApp:
    @pytest.mark.parametrize("again", [False, True], ids=["first time", "tried again"])
    async def test_a_published_app_becomes_the_users_and_signs_in(
        self, client: AsyncClient, published_row: AsyncMock, again: bool
    ) -> None:
        published_row.return_value = object()
        started = ConnectIntegrationResponse(
            status="redirect",
            integration_id="Pub-1",
            name="Ledger",
            redirect_url="https://ledger.test/login",
        )
        with (
            patch(f"{_CONFIG}.add_toolkit_for_user", AsyncMock()) as add_toolkit,
            patch(
                f"{_CONFIG}.add_user_integration",
                AsyncMock(side_effect=ValueError("already added") if again else None),
            ) as add,
            patch(
                f"{_CONFIG}.IntegrationResolver.resolve_for_user",
                AsyncMock(return_value=_resolved()),
            ) as resolve,
            patch(f"{_CONFIG}.initiate_integration_connection", AsyncMock(return_value=started)),
            patch(f"{_CONFIG}.capture"),
        ):
            resp = await client.post(f"{BASE}/Pub-1/connect", json={"redirect_path": "/x"})

        assert resp.json()["redirectUrl"] == "https://ledger.test/login"
        add.assert_awaited_once_with(
            FAKE_USER.user_id, "Pub-1", initial_status=IntegrationStatus.CREATED
        )
        published_row.assert_awaited_once_with("Pub-1")
        resolve.assert_awaited_once_with("Pub-1", FAKE_USER.user_id)
        add_toolkit.assert_not_awaited()

    async def test_adds_the_app_and_answers_with_its_sign_in(self, client: AsyncClient) -> None:
        started = ConnectIntegrationResponse(
            status="redirect",
            integration_id="attio",
            name="Attio",
            redirect_url="https://composio.test/link",
        )
        with (
            patch(
                f"{_CONFIG}.add_toolkit_for_user",
                AsyncMock(return_value=AddedToolkit("attio", "Attio", True, False)),
            ) as add,
            patch(
                f"{_CONFIG}.IntegrationResolver.resolve_for_user",
                AsyncMock(return_value=_resolved()),
            ) as resolve,
            patch(
                f"{_CONFIG}.initiate_integration_connection", AsyncMock(return_value=started)
            ) as initiate,
            patch(f"{_CONFIG}.capture") as capture,
            patch(f"{_CONFIG}.log") as log,
        ):
            resp = await client.post(f"{BASE}/Attio/connect", json={"redirect_path": "/x"})

        assert resp.status_code == 200
        assert resp.json()["redirectUrl"] == "https://composio.test/link"
        add.assert_awaited_once_with(FAKE_USER.user_id, "attio")
        resolve.assert_awaited_once_with("attio", FAKE_USER.user_id)
        assert log.set.call_args_list[0] == call(
            operation="connect_addable_app", user={"id": FAKE_USER.user_id}, toolkit="Attio"
        )
        assert initiate.await_args is not None
        assert initiate.await_args.kwargs["redirect_path"] == "/x"
        capture.assert_called_once_with(
            UserId(FAKE_USER.user_id),
            IntegrationConnectInitiated(integration_id="attio", managed_by="composio"),
        )

    async def test_a_directory_server_signs_in_without_a_composio_app(
        self, client: AsyncClient
    ) -> None:
        server = MCP_DIRECTORY[0]
        started = ConnectIntegrationResponse(
            status="redirect",
            integration_id=server.id,
            name=server.name,
            redirect_url="https://company.test/login",
        )
        with (
            patch(f"{_CONFIG}.add_toolkit_for_user", AsyncMock()) as add,
            patch(
                f"{_CONFIG}.initiate_integration_connection", AsyncMock(return_value=started)
            ) as initiate,
            patch(f"{_CONFIG}.capture"),
        ):
            resp = await client.post(f"{BASE}/{server.id}/connect", json={"redirect_path": "/x"})

        assert resp.json()["redirectUrl"] == "https://company.test/login"
        assert initiate.await_args is not None
        assert initiate.await_args.args[1].platform_integration is server
        add.assert_not_awaited()

    async def test_an_added_app_this_server_has_not_loaded_says_what_to_do(
        self, client: AsyncClient
    ) -> None:
        with (
            patch(
                f"{_CONFIG}.add_toolkit_for_user",
                AsyncMock(return_value=AddedToolkit("attio", "Attio", True, False)),
            ),
            patch(f"{_CONFIG}.IntegrationResolver.resolve_for_user", AsyncMock(return_value=None)),
        ):
            resp = await client.post(f"{BASE}/attio/connect", json={"redirect_path": "/x"})

        body = resp.json()
        assert resp.status_code == 500
        assert {key: body[key] for key in ("message", "why", "fix", "code")} == {
            "message": "The app was added but could not be opened",
            "why": "Toolkit 'attio' is stored but not in this pod's catalog",
            "fix": "Reload the page and connect it from your apps",
            "code": "composio_toolkit_not_loaded",
        }

    async def test_the_limit_refusal_reaches_the_caller(self, client: AsyncClient) -> None:
        refusal = AppError(
            message="You can add up to 20 toolkits of your own",
            status_code=422,
            code="composio_toolkit_limit_reached",
        )
        with (
            patch(f"{_CONFIG}.add_toolkit_for_user", AsyncMock(side_effect=refusal)),
            patch(f"{_CONFIG}.initiate_integration_connection", AsyncMock()) as initiate,
        ):
            resp = await client.post(f"{BASE}/attio/connect", json={"redirect_path": "/x"})

        assert resp.status_code == 422
        assert resp.json()["message"] == "You can add up to 20 toolkits of your own"
        assert resp.json()["code"] == "composio_toolkit_limit_reached"
        initiate.assert_not_awaited()
