"""Adding a Composio app from the marketplace stores it and starts its sign-in, against real Postgres."""

from collections.abc import AsyncIterator, Awaitable, Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock

from composio_client.types.toolkit_list_response import Item as ToolkitListItem
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from app.api.v1.dependencies.oauth_dependencies import (
    get_current_user,
    get_optional_user,
    get_user_id,
)
from app.api.v1.endpoints.integrations import router as integrations_router
from app.config.oauth_config import set_user_toolkit_integrations
from app.core.exception_handlers import register_exception_handlers
from app.models.user_models import AuthenticatedUser
from app.services.composio import toolkit_catalog, toolkit_enablement
from app.services.composio.composio_service import ComposioService
from app.services.integrations import (
    addable_apps,
    integration_connection_service,
    my_integrations,
)
from app.services.providers.provider_credentials_service import ProviderConfig

pytestmark = pytest.mark.usefixtures("real_redis")

API = "/api/v1/integrations"

COPPER = ToolkitListItem.model_validate(
    {
        "deprecated": {"toolkitId": "copper"},
        "is_local_toolkit": False,
        "name": "Copper",
        "slug": "copper",
        "auth_schemes": ["OAUTH2"],
        "composio_managed_auth_schemes": ["OAUTH2"],
        "no_auth": False,
        "meta": {
            "categories": [{"id": "crm", "name": "crm"}],
            "created_at": "",
            "description": "Copper description",
            "logo": "https://logos.composio.dev/api/copper",
            "tools_count": 10,
            "triggers_count": 0,
            "updated_at": "",
            "version": "1",
        },
    }
)


@pytest.fixture
async def composio(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[list[str]]:
    """Fake only Composio's SDK; the real service methods and GAIA's own code run."""
    linked: list[str] = []

    def link(*, auth_config_id: str, **_: object) -> SimpleNamespace:
        linked.append(auth_config_id)
        return SimpleNamespace(id="ca_copper", redirect_url="https://composio.test/link")

    service = ComposioService.__new__(ComposioService)
    sdk = SimpleNamespace(connected_accounts=SimpleNamespace(link=link))
    monkeypatch.setattr(service, "composio", sdk, raising=False)
    service.list_toolkits = AsyncMock(return_value=[COPPER])
    service.get_toolkit = AsyncMock(
        return_value=SimpleNamespace(
            composio_managed_auth_schemes=["OAUTH2"], auth_config_details=[]
        )
    )
    service.create_auth_config = AsyncMock(return_value="ac_copper")
    for module in (toolkit_catalog, toolkit_enablement, integration_connection_service):
        monkeypatch.setattr(module, "get_composio_service", lambda: service)
    # Copper alone: companies' own servers, and what other tests published to this database, are listed too.
    monkeypatch.setattr(addable_apps, "MCP_DIRECTORY", ())
    monkeypatch.setattr(addable_apps, "_published_apps", AsyncMock(return_value=[]))
    for module in (toolkit_catalog, addable_apps):
        monkeypatch.setattr(
            module,
            "resolve_provider_config",
            AsyncMock(return_value=ProviderConfig(api_key="ck_test")),
        )
    monkeypatch.setattr(toolkit_enablement, "_index_toolkit_tools", AsyncMock())
    # The tool registry needs an embedding model; no tool is counted here.
    monkeypatch.setattr(my_integrations, "get_tool_categories", AsyncMock(return_value={}))
    yield linked
    set_user_toolkit_integrations([])


async def test_an_added_app_leaves_the_catalog_and_joins_the_users_list(
    composio: list[str], make_user: Callable[[], Awaitable[str]]
) -> None:
    user_id = await make_user()
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(integrations_router, prefix=API)
    app.dependency_overrides[get_user_id] = lambda: user_id
    for signed_in in (get_current_user, get_optional_user):
        app.dependency_overrides[signed_in] = lambda: AuthenticatedUser(user_id=user_id)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        before = (await client.get(f"{API}/apps")).json()
        connect = await client.post(
            f"{API}/apps/copper/connect", json={"redirect_path": "/integrations"}
        )
        after = (await client.get(f"{API}/apps")).json()
        mine = (await client.get(f"{API}/me")).json()["integrations"]

    assert [item["id"] for item in before["items"]] == ["copper"]
    assert connect.json()["status"] == "redirect", connect.json()
    assert connect.json()["redirectUrl"] == "https://composio.test/link"
    assert composio == ["ac_copper"]
    assert after["items"] == []
    [added] = [item for item in mine if item["id"] == "copper"]
    assert (added["category"], added["connectionState"]) == ("sales", "pending")
