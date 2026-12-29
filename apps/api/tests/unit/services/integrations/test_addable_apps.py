"""The apps a user can still add, searched, paged and counted by category."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import composio_client
import httpx
import pytest

from app.config.oauth_config import MCP_DIRECTORY, set_instance_integrations
from app.constants.integrations import IntegrationCategory, IntegrationStatus
from app.constants.providers import CredentialProviderName
from app.helpers.slug_helpers import generate_integration_slug
from app.models.composio_toolkit_models import ToolkitRecord
from app.models.integration_models import (
    CreatorInfo,
    IntegrationWithCreator,
    UserIntegration,
    WrittenPage,
)
from app.models.mcp_config import MCPConfig
from app.schemas.integrations.composio_setup import ComposioToolkit
from app.schemas.integrations.responses import SimilarApp
from app.services.composio.instance_toolkits import build_toolkit_integration
from app.services.integrations import addable_apps as service
from app.services.providers.provider_credentials_service import ProviderConfig
from app.utils.errors import AppError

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
    _toolkit("copper", "Copper", "crm"),
    _toolkit("pipedrive", "Pipedrive", "crm"),
    _toolkit("figjam", "FigJam", "images & design"),
    _toolkit("affinity", "Affinity", "crm", managed=False),
    _toolkit("hackernews", "Hacker News", "news & lifestyle", no_auth=True),
    _toolkit("enabled", "Enabled", "crm"),
]


@pytest.fixture(autouse=True)
def directory(monkeypatch: pytest.MonkeyPatch) -> None:
    """Empty the MCP directory: a test about it fills it."""
    monkeypatch.setattr(service, "MCP_DIRECTORY", ())


@pytest.fixture(autouse=True)
def published(monkeypatch: pytest.MonkeyPatch) -> list[IntegrationWithCreator]:
    """Return what users have published: nothing, until a test adds some."""
    listed: list[IntegrationWithCreator] = []
    monkeypatch.setattr(
        service.integration_repository, "community_browse", AsyncMock(return_value=listed)
    )
    return listed


def _published(
    integration_id: str, name: str, server_url: str, **overrides: object
) -> IntegrationWithCreator:
    return IntegrationWithCreator.model_validate(
        {
            "integration_id": integration_id,
            "name": name,
            "description": f"{name} description",
            "category": "sales",
            "managed_by": "mcp",
            "source": "custom",
            "created_by": "9" * 24,
            "is_public": True,
            # A second app of a name gets a numbered page, which its name alone cannot give.
            "slug": f"{name.lower()}-mcp-sales-2",
            "mcp_config": MCPConfig(server_url=server_url, requires_auth=True, auth_type="bearer"),
            "creator": CreatorInfo(name="Ada", picture="https://ada.test/me.png"),
            **overrides,
        }
    )


@pytest.fixture
def cached(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    catalog = AsyncMock(return_value=CATALOG)
    monkeypatch.setattr(service, "cached_toolkits", catalog)
    monkeypatch.setattr(
        service,
        "resolve_provider_config",
        AsyncMock(return_value=ProviderConfig(api_key="ck_test")),
    )
    return catalog


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch) -> list[UserIntegration]:
    added: list[UserIntegration] = []
    monkeypatch.setattr(
        service.user_integration_repository,
        "list_for_user",
        AsyncMock(side_effect=lambda user_id: added if user_id == USER else []),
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
    page = await service.addable_apps(USER, query, category, offset, limit)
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
        assert await _page() == (["copper", "figjam"], 2)
    finally:
        set_instance_integrations([])


async def test_an_app_is_listed_as_a_not_connected_integration(
    cached: AsyncMock, rows: list[UserIntegration]
) -> None:
    page = await service.addable_apps(USER, "copper", None, 0, 50)

    [item] = page.items
    assert (item.id, item.name, item.category, item.connection_state, item.icon_url) == (
        "copper",
        "Copper",
        IntegrationCategory.SALES,
        "disconnected",
        "https://logos.composio.dev/api/copper",
    )
    assert (item.managed_by, item.available, item.tool_count) == ("composio", True, 7)
    assert (item.requires_auth, item.auth_type, item.slug) == (True, "oauth", "copper")


def test_a_companys_own_server_is_an_app_to_add_with_everything_its_card_shows() -> None:
    server = MCP_DIRECTORY[0]

    app = service.directory_app(server)

    assert app.categories == (server.category,)
    assert (app.item.requires_auth, app.item.auth_type) == (True, "oauth")
    assert (app.item.slug, app.item.icon_url) == (server.id, server.icon_url)
    assert server.icon_url


async def test_an_app_the_catalog_has_under_another_name_is_not_offered_again(
    cached: AsyncMock, rows: list[UserIntegration]
) -> None:
    same_id = MCP_DIRECTORY[0].model_copy(update={"id": "copper", "name": "Sales records"})
    same_toolkit = build_toolkit_integration(
        ToolkitRecord(slug="pipedrive", name="Deals", description="", auth_scheme="OAUTH2"),
        origin="instance",
    ).model_copy(update={"id": "deals"})
    set_instance_integrations([same_id, same_toolkit])
    try:
        assert await _page() == (["figjam", "enabled"], 2)
    finally:
        set_instance_integrations([])


async def test_the_categories_leave_out_what_the_user_already_added(
    cached: AsyncMock, rows: list[UserIntegration]
) -> None:
    rows.append(_row("copper"))

    _, sales = (await service.addable_app_categories(USER)).categories

    assert [i.id for i in sales.first] == ["pipedrive", "enabled"]


async def test_search_and_category_filter_on_the_server_and_total_counts_every_match(
    cached: AsyncMock, rows: list[UserIntegration]
) -> None:
    assert await _page(query="figj") == (["figjam"], 1)
    assert await _page(category=IntegrationCategory.SALES) == (
        ["copper", "pipedrive", "enabled"],
        3,
    )
    assert await _page(category=IntegrationCategory.SALES, offset=1, limit=1) == (["pipedrive"], 3)


async def test_each_category_counts_its_apps_and_holds_only_the_first_few(
    cached: AsyncMock, rows: list[UserIntegration]
) -> None:
    cached.return_value = [
        *CATALOG,
        *(_toolkit(f"crm{n}", f"Crm {n}", "crm") for n in range(service.APPS_SHOWN_PER_CATEGORY)),
    ]

    design, sales = (await service.addable_app_categories(USER)).categories

    assert (design.category, design.total, [i.id for i in design.first]) == (
        IntegrationCategory.DESIGN,
        1,
        ["figjam"],
    )
    assert (sales.category, sales.total) == (IntegrationCategory.SALES, 9)
    assert [i.id for i in sales.first] == ["copper", "pipedrive", "enabled", "crm0", "crm1", "crm2"]


async def test_one_name_is_listed_once_without_a_key_and_never_beside_the_built_in_app(
    cached: AsyncMock, rows: list[UserIntegration]
) -> None:
    cached.return_value = [
        _toolkit("copper", "Copper", "crm", managed=False).model_copy(
            update={"auth_schemes": ["API_KEY"]}
        ),
        _toolkit("copper_mcp", "Copper MCP", "crm"),
        _toolkit("copper_again", "copper", "crm"),
        _toolkit("google_calendar_two", "Google Calendar", "calendar"),
    ]

    assert await _page() == (["copper_mcp"], 1)
    assert [i.name for i in (await service.addable_apps(USER, "", None, 0, 50)).items] == ["Copper"]


async def test_without_a_composio_key_the_page_is_empty_and_composio_is_not_asked(
    cached: AsyncMock, rows: list[UserIntegration], monkeypatch: pytest.MonkeyPatch
) -> None:
    key = AsyncMock(return_value=None)
    monkeypatch.setattr(service, "resolve_provider_config", key)

    page = await service.addable_apps(USER, "", None, 0, 50)

    assert (page.items, page.total) == ([], 0)
    assert (await service.addable_app_categories(USER)).categories == []
    key.assert_awaited_with(CredentialProviderName.COMPOSIO)
    cached.assert_not_awaited()


async def test_a_companys_own_server_is_listed_first_and_stands_for_its_composio_app(
    cached: AsyncMock, rows: list[UserIntegration], monkeypatch: pytest.MonkeyPatch
) -> None:
    server = MCP_DIRECTORY[0].model_copy(update={"id": "copper-mcp", "name": "Copper MCP"})
    monkeypatch.setattr(service, "MCP_DIRECTORY", (server,))

    page = await service.addable_apps(USER, "", None, 0, 50)

    assert [(i.id, i.managed_by, i.origin) for i in page.items][:2] == [
        ("copper-mcp", "mcp", "directory"),
        ("pipedrive", "composio", "user"),
    ]
    assert "copper" not in [i.id for i in page.items]


async def test_the_directory_is_listed_without_a_composio_key_until_the_user_adds_the_server(
    cached: AsyncMock, rows: list[UserIntegration], monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = MCP_DIRECTORY[:2]
    monkeypatch.setattr(service, "MCP_DIRECTORY", (first, second))
    monkeypatch.setattr(service, "resolve_provider_config", AsyncMock(return_value=None))
    rows.append(_row(first.id))

    assert await _page() == ([second.id], 1)


@pytest.mark.parametrize(
    "failure",
    [
        AppError(message="Composio rejected the saved API key", status_code=422),
        composio_client.APIConnectionError(request=httpx.Request("GET", "https://composio.test")),
    ],
    ids=["key refused", "unreachable"],
)
async def test_companies_own_servers_stay_listed_while_composio_fails(
    cached: AsyncMock,
    rows: list[UserIntegration],
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
) -> None:
    server = MCP_DIRECTORY[0]
    monkeypatch.setattr(service, "MCP_DIRECTORY", (server,))
    cached.side_effect = failure

    assert await _page() == ([server.id], 1)


async def test_a_visitor_sees_every_app_beyond_the_built_in_ones(
    cached: AsyncMock, rows: list[UserIntegration]
) -> None:
    rows.append(_row("copper"))

    page = await service.addable_apps(None, "", None, 0, 50)

    assert "copper" in [i.id for i in page.items]
    assert "github" not in [i.id for i in page.items]


async def test_a_page_address_finds_its_app_in_either_catalog(
    cached: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = MCP_DIRECTORY[0]
    monkeypatch.setattr(service, "MCP_DIRECTORY", (server,))
    cached.return_value = [_toolkit("zoho_bigin", "Zoho Bigin", "crm")]

    found = [await service.app_at_page(slug) for slug in (server.id, "zoho-bigin", "nothing")]

    assert [app and app.slug for app in found] == [server.id, "zoho_bigin", None]


async def test_an_outage_never_reports_a_composio_apps_page_as_gone(
    cached: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = MCP_DIRECTORY[0]
    monkeypatch.setattr(service, "MCP_DIRECTORY", (server,))
    cached.side_effect = AppError(message="Composio is unreachable")

    found = await service.app_at_page(server.id)

    assert found is not None and found.slug == server.id
    with pytest.raises(AppError):
        await service.app_at_page("zoho-bigin")


async def test_the_app_list_is_built_once_a_minute_not_for_every_page(
    cached: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a crawl of the app pages rebuilt the list 45 times a second and held the API for 22 s."""
    now = 1000.0
    monkeypatch.setattr(service, "monotonic", lambda: now)

    for _ in range(3):
        found = await service.app_at_page("copper")
        assert found is not None and found.slug == "copper"
    assert cached.await_count == 1

    cached.return_value = [_toolkit("zoho_bigin", "Zoho Bigin", "crm")]
    now += 59.9
    assert await service.app_at_page("zoho-bigin") is None
    now += 0.1
    assert await service.app_at_page("zoho-bigin") is not None
    assert cached.await_count == 2


async def test_a_failed_read_of_the_app_list_is_tried_again_at_once(cached: AsyncMock) -> None:
    cached.side_effect = AppError(message="Composio is unreachable")
    with pytest.raises(AppError):
        await service.app_at_page("copper")
    cached.side_effect = None

    assert await service.app_at_page("copper") is not None


async def test_similar_apps_keep_their_order_and_leave_out_one_not_offered_here(
    cached: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = MCP_DIRECTORY[0]
    ids = ("figjam", "gmail", "not-offered", server.id)
    monkeypatch.setattr(service, "similar_app_ids", lambda: {"copper": ids})

    similar = await service.apps_like("copper")

    assert [app.integration_id for app in similar] == ["figjam", "gmail", server.id]
    assert similar[0] == SimilarApp(
        integration_id="figjam",
        slug="figjam",
        name="FigJam",
        description="FigJam description",
        category="design",
        icon_url="https://logos.composio.dev/api/figjam",
    )


async def test_an_app_with_no_matches_reads_no_catalog(
    cached: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "similar_app_ids", dict)

    assert await service.apps_like("copper") == []
    cached.assert_not_awaited()


async def test_a_published_app_is_listed_after_gaias_with_its_maker_but_not_their_id(
    cached: AsyncMock, rows: list[UserIntegration], published: list[IntegrationWithCreator]
) -> None:
    published.append(_published("pub-1", "Copper", "https://mcp.ada.test/mcp"))

    page = await service.addable_apps(USER, "", IntegrationCategory.SALES, 0, 50)

    # A namesake on another server keeps its place; the maker's name tells the two apart.
    assert [i.id for i in page.items] == ["copper", "pipedrive", "enabled", "pub-1"]
    item = page.items[-1]
    assert (item.source, item.connection_state, item.slug) == (
        "custom",
        "disconnected",
        "copper-mcp-sales-2",
    )
    assert item.creator is not None and item.creator.name == "Ada"
    assert item.created_by is None
    # It asks for a key, so the page opens the key form instead of a sign-in.
    assert [method.kind for method in item.connect_methods] == ["key"]
    _, sales = (await service.addable_app_categories(USER)).categories
    assert sales.total == 4


async def test_a_server_is_listed_once_and_never_beside_gaias_own(
    cached: AsyncMock,
    rows: list[UserIntegration],
    published: list[IntegrationWithCreator],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    known = next(server for server in MCP_DIRECTORY if server.mcp_config)
    assert known.mcp_config is not None
    ask = AsyncMock(return_value=published)
    monkeypatch.setattr(service.integration_repository, "community_browse", ask)
    published += [
        _published("ours", "Ours again", known.mcp_config.server_url),
        _published("first", "First", "https://mcp.ada.test/mcp"),
        _published("second", "Second", "https://MCP.ada.test/mcp/"),
    ]

    ids, _ = await _page()

    assert ids[-1] == "first"
    assert not {"ours", "second"} & set(ids)
    # Every published app, the most added first: that one is kept of two at one server.
    ask.assert_awaited_once_with("popular", "all", offset=0, limit=0)


async def test_a_published_app_without_a_stored_page_name_gets_its_generated_one(
    cached: AsyncMock, rows: list[UserIntegration], published: list[IntegrationWithCreator]
) -> None:
    published.append(
        _published("pub-1", "Ledger", "https://mcp.ada.test/mcp", slug=None, clone_count=3)
    )

    [item] = (await service.addable_apps(USER, "ledger", None, 0, 50)).items

    assert (item.slug, item.clone_count) == (generate_integration_slug("Ledger", "sales"), 3)


async def test_a_published_app_the_user_added_is_no_longer_offered(
    cached: AsyncMock, rows: list[UserIntegration], published: list[IntegrationWithCreator]
) -> None:
    published.append(_published("pub-1", "Ledger", "https://mcp.ada.test/mcp"))
    assert await _page(query="ledger") == (["pub-1"], 1)

    rows.append(_row("pub-1"))

    assert await _page(query="ledger") == ([], 0)


def _written(integration_id: str) -> WrittenPage:
    return WrittenPage(
        integration_id=integration_id,
        name=integration_id,
        description="",
        updated_at=datetime(2026, 12, 29, tzinfo=UTC),
    )


@pytest.mark.parametrize(
    ("failure", "listed"),
    [
        pytest.param(None, ["gmail", "copper", "server"], id="composio answers"),
        pytest.param(
            AppError(message="Composio is unreachable"),
            ["gmail", "copper", "server", "sentfromai"],
            id="composio is down",
        ),
    ],
)
async def test_a_page_whose_app_composio_withdrew_is_not_listed(
    cached: AsyncMock, monkeypatch: pytest.MonkeyPatch, failure: Exception | None, listed: list[str]
) -> None:
    """2026-12-29: the sitemap sent search engines to /marketplace/sentfromai, a 404."""
    server = MCP_DIRECTORY[0].model_copy(update={"id": "server"})
    monkeypatch.setattr(service, "MCP_DIRECTORY", (server,))
    pages = [_written(i) for i in ("gmail", "copper", "server", "sentfromai")]
    monkeypatch.setattr(
        service.integration_repository, "written_pages", AsyncMock(return_value=pages)
    )
    cached.side_effect = failure

    assert [page.integration_id for page in await service.pages_offered()] == listed
