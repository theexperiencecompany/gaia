"""The Composio apps a user can still add, searched and paged."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from app.config.oauth_config import set_instance_integrations
from app.constants.integrations import IntegrationCategory, IntegrationStatus
from app.models.composio_toolkit_models import ToolkitRecord
from app.models.integration_models import UserIntegration
from app.schemas.integrations.composio_setup import ComposioToolkit
from app.services.composio.instance_toolkits import build_toolkit_integration
from app.services.integrations import composio_apps
from app.services.integrations.composio_apps import addable_composio_apps
from app.services.providers.provider_credentials_service import ProviderConfig

USER = "1" * 24


def _toolkit(
    slug: str, name: str, category: str, *, managed: bool = True, no_auth: bool = False
) -> ComposioToolkit:
    return ComposioToolkit(
        slug=slug,
        name=name,
        description=f"{name} description",
        logo=f"https://logos.composio.dev/api/{slug}",
        categories=[category],
        auth_schemes=["OAUTH2"],
        composio_managed=managed,
        no_auth=no_auth,
        tools_count=7,
        triggers_count=0,
    )


CATALOG = [
    _toolkit("github", "GitHub", "developer tools"),
    _toolkit("attio", "Attio", "crm"),
    _toolkit("pipedrive", "Pipedrive", "crm"),
    _toolkit("figjam", "FigJam", "images & design"),
    _toolkit("affinity", "Affinity", "crm", managed=False),
    _toolkit("hackernews", "Hacker News", "news & lifestyle", no_auth=True),
    _toolkit("enabled", "Enabled", "crm"),
]


@pytest.fixture
def cached(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    catalog = AsyncMock(return_value=CATALOG)
    monkeypatch.setattr(composio_apps, "cached_toolkits", catalog)
    monkeypatch.setattr(
        composio_apps,
        "resolve_provider_config",
        AsyncMock(return_value=ProviderConfig(api_key="ck_test")),
    )
    return catalog


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch) -> list[UserIntegration]:
    added: list[UserIntegration] = []
    monkeypatch.setattr(
        composio_apps.user_integration_repository,
        "list_for_user",
        AsyncMock(return_value=added),
    )
    return added


def _row(integration_id: str) -> UserIntegration:
    return UserIntegration(
        user_id=USER,
        integration_id=integration_id,
        status=IntegrationStatus.CREATED,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        connected_at=None,
    )


async def _page(
    query: str = "", category: IntegrationCategory | None = None, offset: int = 0, limit: int = 50
) -> tuple[list[str], int]:
    page = await addable_composio_apps(USER, query, category, offset, limit)
    return [item.id for item in page.items], page.total


async def test_only_apps_the_user_could_still_add_are_listed(
    cached: AsyncMock, rows: list[UserIntegration]
) -> None:
    rows.append(_row("pipedrive"))
    set_instance_integrations(
        [
            build_toolkit_integration(
                ToolkitRecord(slug="enabled", name="Enabled", description="", auth_scheme="OAUTH2"),
                origin="instance",
            )
        ]
    )
    try:
        assert await _page() == (["attio", "figjam"], 2)
    finally:
        set_instance_integrations([])


async def test_an_app_is_listed_as_a_not_connected_integration(
    cached: AsyncMock, rows: list[UserIntegration]
) -> None:
    page = await addable_composio_apps(USER, "attio", None, 0, 50)

    [item] = page.items
    assert (item.id, item.name, item.category, item.connection_state, item.icon_url) == (
        "attio",
        "Attio",
        IntegrationCategory.SALES,
        "disconnected",
        "https://logos.composio.dev/api/attio",
    )
    assert (item.managed_by, item.available, item.tool_count) == ("composio", True, 7)


async def test_search_and_category_filter_on_the_server_and_total_counts_every_match(
    cached: AsyncMock, rows: list[UserIntegration]
) -> None:
    assert await _page(query="figj") == (["figjam"], 1)
    assert await _page(category=IntegrationCategory.SALES) == (["attio", "pipedrive", "enabled"], 3)
    assert await _page(category=IntegrationCategory.SALES, offset=1, limit=1) == (["pipedrive"], 3)


async def test_the_categories_cover_every_addable_app_whatever_is_searched(
    cached: AsyncMock, rows: list[UserIntegration]
) -> None:
    page = await addable_composio_apps(USER, "figj", IntegrationCategory.DESIGN, 0, 50)

    assert page.categories == [IntegrationCategory.DESIGN, IntegrationCategory.SALES]


async def test_without_a_composio_key_the_page_is_empty_and_composio_is_not_asked(
    cached: AsyncMock, rows: list[UserIntegration], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(composio_apps, "resolve_provider_config", AsyncMock(return_value=None))

    page = await addable_composio_apps(USER, "", None, 0, 50)

    assert (page.items, page.total, page.categories) == ([], 0, [])
    cached.assert_not_awaited()
