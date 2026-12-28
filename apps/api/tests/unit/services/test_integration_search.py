"""Unit tests for the shared integration search both agent tiers run."""

from unittest.mock import AsyncMock, patch

import pytest

from app.config.oauth_config import MCP_DIRECTORY, OAUTH_INTEGRATIONS
from app.constants.integrations import (
    MAX_INTEGRATION_SEARCH_RESULTS,
    MAX_MY_INTEGRATIONS_RESULTS,
    MAX_SUGGESTED_FOR_LLM,
    IntegrationStatus,
)
from app.constants.providers import CredentialProviderName
from app.schemas.integrations.composio_setup import ComposioToolkit
from app.schemas.integrations.responses import (
    CommunityIntegrationItem,
    CommunityListResponse,
    MyIntegrationItem,
    MyIntegrationsResponse,
)
from app.services.integrations.integration_search import (
    find_integrations,
    match_integration,
    match_public_integrations,
)
from tests.helpers import present

MODULE = "app.services.integrations.integration_search"
USER = "user-1"


@pytest.fixture(autouse=True)
def directory(monkeypatch: pytest.MonkeyPatch) -> None:
    """Empty the MCP directory: a test about it fills it."""
    monkeypatch.setattr(f"{MODULE}.MCP_DIRECTORY", ())


def _mine(
    integration_id: str, *, connected: bool = False, **overrides: object
) -> MyIntegrationItem:
    fields: dict[str, object] = {
        "id": integration_id,
        "name": integration_id.title(),
        "description": "",
        "category": "productivity",
        "source": "platform",
        "origin": "code",
        "managed_by": "composio",
        "status": IntegrationStatus.CONNECTED if connected else "not_connected",
        "available": True,
    }
    fields.update(overrides)
    return MyIntegrationItem.model_validate(fields)


def _public(integration_id: str, **overrides: str | None) -> CommunityIntegrationItem:
    fields: dict[str, str | None] = {
        "integration_id": integration_id,
        "slug": integration_id,
        "name": integration_id,
        "description": "",
        "category": "productivity",
    }
    fields.update(overrides)
    return CommunityIntegrationItem.model_validate(fields)


def _catalogue(*items: MyIntegrationItem) -> AsyncMock:
    return AsyncMock(return_value=MyIntegrationsResponse(integrations=list(items)))


class TestMatchPublicIntegrations:
    async def test_excludes_what_the_user_owns_case_insensitively_and_caps(self) -> None:
        marketplace = AsyncMock(
            return_value=CommunityListResponse(
                integrations=[_public("NOTION"), _public("stripe"), _public("hubspot")]
            )
        )
        with patch(f"{MODULE}.list_community_integrations", marketplace):
            matched = await match_public_integrations("crm", exclude_ids={"notion"}, limit=1)

        assert [i.integration_id for i in matched] == ["stripe"]

    async def test_over_fetches_by_the_excluded_count_so_exclusions_cannot_crowd_out_hits(
        self,
    ) -> None:
        marketplace = AsyncMock(return_value=CommunityListResponse(integrations=[]))
        with patch(f"{MODULE}.list_community_integrations", marketplace):
            await match_public_integrations("crm", exclude_ids={"a", "b", "c"}, limit=5)

        marketplace.assert_awaited_once_with(search="crm", limit=8)


BUILT_IN_TOOLKIT = next(
    i.composio_config.toolkit.lower() for i in OAUTH_INTEGRATIONS if i.composio_config
)


def _toolkit(
    slug: str,
    *,
    name: str | None = None,
    description: str = "expense tracking",
    managed: bool = True,
    no_auth: bool = False,
) -> ComposioToolkit:
    return ComposioToolkit(
        slug=slug,
        name=name or slug.title(),
        description=description,
        logo=None,
        categories=["accounting"],
        auth_schemes=["OAUTH2"],
        composio_managed=managed,
        no_auth=no_auth,
        tools_count=3,
        triggers_count=0,
    )


class _Seams:
    """The collaborators find_integrations reaches across: Composio, the marketplace, the user's list."""

    def __init__(self) -> None:
        self.mine: list[MyIntegrationItem] = []
        self.public: list[CommunityIntegrationItem] = []
        self.toolkits: list[ComposioToolkit] = []
        self.instance_slugs: set[str] = set()
        self.composio_key: object | None = object()
        self.composio_key_lookup = AsyncMock(side_effect=lambda _name: self.composio_key)
        self.marketplace = AsyncMock(
            side_effect=lambda **_: CommunityListResponse(integrations=self.public)
        )
        self.catalogue = AsyncMock(side_effect=lambda: self.toolkits)
        self.my_integrations = AsyncMock(
            side_effect=lambda _user: MyIntegrationsResponse(integrations=self.mine)
        )


@pytest.fixture
def seams():
    state = _Seams()
    catalog = "app.services.composio.toolkit_catalog"
    with (
        patch(f"{MODULE}.get_my_integrations", state.my_integrations),
        patch(f"{MODULE}.list_community_integrations", state.marketplace),
        patch(f"{MODULE}.cached_toolkits", state.catalogue),
        patch(f"{MODULE}.resolve_provider_config", state.composio_key_lookup),
        patch(f"{catalog}.resolve_auth_configs", AsyncMock(return_value={})),
        patch(
            f"{catalog}.stored_toolkits",
            AsyncMock(side_effect=lambda: dict.fromkeys(state.instance_slugs)),
        ),
    ):
        yield state


class TestMatchIntegration:
    def test_matches_id_or_name_case_insensitively(self) -> None:
        items = [_mine("gmail", name="Gmail"), _mine("notion", name="Notion Workspace")]

        assert match_integration(items, " GMAIL ") is items[0]
        assert match_integration(items, "notion workspace") is items[1]

    def test_matches_an_id_that_differs_from_the_name(self) -> None:
        items = [_mine("crm-x", name="Other Name")]

        assert match_integration(items, "CRM-X") is items[0]

    def test_matches_a_platform_short_name(self) -> None:
        platform = next(i for i in OAUTH_INTEGRATIONS if i.short_name)
        items = [_mine(platform.id, name="Display Name Differs")]

        assert match_integration(items, present(platform.short_name).upper()) is items[0]

    def test_the_users_custom_integration_wins_over_a_platform_namesake(self) -> None:
        platform = _mine("notion", name="Notion")
        custom = _mine("custom-notion", name="Notion", source="custom")

        assert match_integration([platform, custom], "notion") is custom

    def test_no_match_or_a_blank_name_is_none(self) -> None:
        assert match_integration([_mine("gmail")], "slack") is None
        assert match_integration([_mine("gmail")], "  ") is None


class TestFindIntegrations:
    async def test_a_blank_query_lists_own_only_and_calls_neither_catalogue_nor_marketplace(
        self, seams: _Seams
    ) -> None:
        seams.mine = [_mine("gmail"), _mine("notion", connected=True)]

        result = await find_integrations(USER, "  ")

        assert [hit["id"] for hit in result["integrations"]] == ["notion", "gmail"]
        assert result["truncated"] is False
        assert result["query"] == "  "
        seams.marketplace.assert_not_awaited()
        seams.catalogue.assert_not_awaited()

    async def test_own_come_before_public_before_composio(self, seams: _Seams) -> None:
        seams.mine = [_mine("gmail", description="expense email")]
        seams.public = [_public("hubspot")]
        seams.toolkits = [_toolkit("splitwise")]

        result = await find_integrations(USER, "expense")

        assert [(hit["id"], hit["source"], hit["status"]) for hit in result["integrations"]] == [
            ("gmail", "platform", "not_connected"),
            ("hubspot", "public", "not_added"),
            ("splitwise", "composio", "not_added"),
        ]

    async def test_a_companys_own_server_is_a_hit_and_stands_for_its_composio_app(
        self, seams: _Seams, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        server = MCP_DIRECTORY[0].model_copy(
            update={"id": "splitwise-mcp", "name": "Splitwise", "description": "Split an expense"}
        )
        monkeypatch.setattr(f"{MODULE}.MCP_DIRECTORY", (server,))
        seams.toolkits = [_toolkit("splitwise", name="Splitwise")]

        result = await find_integrations(USER, "expense")

        assert result["integrations"] == [
            {
                "id": "splitwise-mcp",
                "name": "Splitwise",
                "description": "Split an expense",
                "category": server.category,
                "source": "platform",
                "status": "not_added",
                "slug": "splitwise-mcp",
                "icon_url": server.icon_url,
            }
        ]

    async def test_each_source_maps_every_field_of_its_hit(self, seams: _Seams) -> None:
        seams.mine = [
            _mine(
                "gmail",
                name="Gmail",
                description="expense\n  email",
                category="mail",
                connected=True,
                slug="gmail-slug",
                icon_url="https://icons/gmail.png",
            )
        ]
        seams.public = [
            _public(
                "hubspot",
                name="HubSpot",
                description="expense\n crm",
                category="sales",
                slug="hubspot-slug",
                icon_url="https://icons/hubspot.png",
            )
        ]
        seams.toolkits = [
            _toolkit("splitwise", name="Splitwise", description="expense\n splitting").model_copy(
                update={
                    "logo": "https://logos/splitwise.png",
                    "categories": ["accounting", "other"],
                }
            )
        ]

        result = await find_integrations(USER, "expense")

        assert result == {
            "integrations": [
                {
                    "id": "gmail",
                    "name": "Gmail",
                    "description": "expense email",
                    "category": "mail",
                    "source": "platform",
                    "status": IntegrationStatus.CONNECTED,
                    "slug": "gmail-slug",
                    "icon_url": "https://icons/gmail.png",
                },
                {
                    "id": "hubspot",
                    "name": "HubSpot",
                    "description": "expense crm",
                    "category": "sales",
                    "source": "public",
                    "status": "not_added",
                    "slug": "hubspot-slug",
                    "icon_url": "https://icons/hubspot.png",
                },
                {
                    "id": "splitwise",
                    "name": "Splitwise",
                    "description": "expense splitting",
                    "category": "finance",
                    "source": "composio",
                    "status": "not_added",
                    "slug": None,
                    "icon_url": "https://logos/splitwise.png",
                },
            ],
            "truncated": False,
            "query": "expense",
        }
        seams.my_integrations.assert_awaited_once_with(USER)
        seams.marketplace.assert_awaited_once_with(
            search="expense", limit=MAX_INTEGRATION_SEARCH_RESULTS + 1 + 1
        )

    async def test_connected_own_integrations_come_first(self, seams: _Seams) -> None:
        seams.mine = [
            _mine("crm-a", category="crm"),
            _mine("crm-b", category="crm", connected=True),
        ]

        result = await find_integrations(USER, "crm")

        assert [hit["id"] for hit in result["integrations"]] == ["crm-b", "crm-a"]

    async def test_own_match_on_category_and_never_include_unavailable_ones(
        self, seams: _Seams
    ) -> None:
        seams.mine = [
            _mine("gmail", category="communication"),
            _mine("outlook", category="communication", available=False),
            _mine("linear", category="issues"),
        ]

        result = await find_integrations(USER, "communication")

        assert [hit["id"] for hit in result["integrations"]] == ["gmail"]

    async def test_public_hits_exclude_what_the_user_owns(self, seams: _Seams) -> None:
        seams.mine = [_mine("notion", description="notes")]
        seams.public = [_public("NOTION"), _public("hubspot")]

        result = await find_integrations(USER, "notes")

        assert [hit["id"] for hit in result["integrations"] if hit["source"] == "public"] == [
            "hubspot"
        ]

    async def test_composio_hits_drop_built_ins_instance_toolkits_owned_and_no_sign_in(
        self, seams: _Seams
    ) -> None:
        seams.mine = [_mine("owned-id", name="Owned Name")]
        seams.instance_slugs = {"instancekit"}
        seams.toolkits = [
            _toolkit(BUILT_IN_TOOLKIT),
            _toolkit("instancekit"),
            _toolkit("owned-id"),
            _toolkit("other", name="Owned Name"),
            _toolkit("needs-keys", managed=False),
            _toolkit("no-sign-in", no_auth=True),
            _toolkit("splitwise"),
        ]

        result = await find_integrations(USER, "expense")

        composio = [
            (hit["id"], hit["status"])
            for hit in result["integrations"]
            if hit["source"] == "composio"
        ]
        assert composio == [("needs-keys", "needs_setup"), ("splitwise", "not_added")]

    async def test_a_toolkit_with_no_sign_in_here_loses_to_the_connector_gaia_ships(
        self, seams: _Seams
    ) -> None:
        seams.toolkits = [
            _toolkit("hetzner", managed=False),
            _toolkit("attio"),
            _toolkit("needs-keys", managed=False),
        ]

        result = await find_integrations(USER, "expense")

        assert [hit["id"] for hit in result["integrations"]] == ["attio", "needs-keys"]

    async def test_composio_hits_skip_ids_the_marketplace_already_listed(
        self, seams: _Seams
    ) -> None:
        seams.public = [_public("splitwise")]
        seams.toolkits = [_toolkit("splitwise")]

        result = await find_integrations(USER, "expense")

        assert [(hit["id"], hit["source"]) for hit in result["integrations"]] == [
            ("splitwise", "public")
        ]

    async def test_composio_hits_are_capped_and_flag_truncation(self, seams: _Seams) -> None:
        seams.toolkits = [_toolkit(f"app{i}") for i in range(MAX_SUGGESTED_FOR_LLM + 1)]

        result = await find_integrations(USER, "expense")

        assert len(result["integrations"]) == MAX_SUGGESTED_FOR_LLM
        assert result["truncated"] is True

    async def test_a_capped_own_list_flags_truncation_with_or_without_a_query(
        self, seams: _Seams
    ) -> None:
        seams.mine = [
            _mine(f"crm-{i}", category="crm") for i in range(MAX_MY_INTEGRATIONS_RESULTS + 1)
        ]

        blank = await find_integrations(USER, "")
        searched = await find_integrations(USER, "crm")

        assert len(blank["integrations"]) == MAX_MY_INTEGRATIONS_RESULTS
        assert blank["truncated"] is True
        assert searched["truncated"] is True

    async def test_public_hits_are_capped_and_flag_truncation(self, seams: _Seams) -> None:
        seams.public = [_public(f"pub{i}") for i in range(MAX_INTEGRATION_SEARCH_RESULTS + 1)]

        result = await find_integrations(USER, "expense")

        assert len(result["integrations"]) == MAX_INTEGRATION_SEARCH_RESULTS
        assert result["truncated"] is True

    async def test_an_exact_fit_is_not_truncated(self, seams: _Seams) -> None:
        seams.toolkits = [_toolkit(f"app{i}") for i in range(MAX_SUGGESTED_FOR_LLM)]

        result = await find_integrations(USER, "expense")

        assert result["truncated"] is False

    async def test_an_added_user_toolkit_shows_as_own_not_as_a_composio_hit(
        self, seams: _Seams
    ) -> None:
        seams.mine = [_mine("splitwise", description="expense", origin="user")]
        seams.toolkits = [_toolkit("splitwise")]

        result = await find_integrations(USER, "expense")

        [hit] = result["integrations"]
        assert (hit["id"], hit["source"], hit["status"]) == (
            "splitwise",
            "platform",
            "not_connected",
        )

    async def test_no_composio_key_means_no_composio_hits(self, seams: _Seams) -> None:
        seams.composio_key = None
        seams.toolkits = [_toolkit("splitwise")]

        result = await find_integrations(USER, "expense")

        assert result["integrations"] == []
        seams.catalogue.assert_not_awaited()
        seams.composio_key_lookup.assert_awaited_once_with(CredentialProviderName.COMPOSIO)

    async def test_descriptions_are_one_line_of_at_most_160_characters(self, seams: _Seams) -> None:
        seams.toolkits = [_toolkit("splitwise", description="x\n" * 200)]

        result = await find_integrations(USER, "splitwise")

        description = result["integrations"][0]["description"]
        assert "\n" not in description
        assert len(description) == 160

    async def test_a_composio_error_propagates(self, seams: _Seams) -> None:
        seams.catalogue.side_effect = RuntimeError("composio down")

        with pytest.raises(RuntimeError, match="composio down"):
            await find_integrations(USER, "expense")

    async def test_a_marketplace_error_propagates(self, seams: _Seams) -> None:
        seams.marketplace.side_effect = RuntimeError("marketplace down")

        with pytest.raises(RuntimeError, match="marketplace down"):
            await find_integrations(USER, "expense")


class TestOneHitPerProvider:
    """Integrations reaching one provider come back as one hit, the rest named as alternatives."""

    async def test_the_better_ranked_one_leads_and_names_the_other(self, seams: _Seams) -> None:
        seams.mine = [
            _mine("github-cli", name="GitHub CLI", description="source control gh"),
            _mine("github", name="GitHub", description="source control repos"),
            _mine("notion", name="Notion", description="source control pages"),
        ]

        result = await find_integrations(USER, "source control")

        by_id = {hit["id"]: hit for hit in result["integrations"]}
        assert list(by_id) == ["github-cli", "notion"]
        assert by_id["github-cli"]["alternatives"] == ["github"]
        assert "alternatives" not in by_id["notion"]

    async def test_a_surface_named_only_by_its_display_name_ranks_first(
        self, seams: _Seams
    ) -> None:
        seams.mine = [
            _mine("ghtool", name="Tool", description="a hub cli"),
            _mine("hubx", name="Hub CLI", description="gh"),
        ]

        result = await find_integrations(USER, "hub cli")

        assert [hit["id"] for hit in result["integrations"]] == ["hubx", "ghtool"]

    async def test_a_named_surface_wins_over_the_sibling_ranked_first(self, seams: _Seams) -> None:
        seams.mine = [
            _mine("github", name="GitHub", description="repos"),
            _mine("github-cli", name="GitHub CLI", description="gh"),
        ]

        result = await find_integrations(USER, "github cli")

        assert [hit["id"] for hit in result["integrations"]] == ["github-cli"]
        assert result["integrations"][0]["alternatives"] == ["github"]

    async def test_a_surface_named_only_by_its_id_wins(self, seams: _Seams) -> None:
        seams.mine = [
            _mine("github", name="Code host", description="github cli"),
            _mine("github-cli", name="Terminal", description="github cli"),
        ]

        result = await find_integrations(USER, "github cli")

        assert [hit["id"] for hit in result["integrations"]] == ["github-cli"]

    async def test_a_catalogue_id_wins_over_the_connector_ranked_first(self, seams: _Seams) -> None:
        seams.mine = [
            _mine("github-cli", name="GitHub CLI", description="gh"),
            _mine("github", name="GitHub", description="repos"),
        ]

        result = await find_integrations(USER, "github")

        assert [hit["id"] for hit in result["integrations"]] == ["github"]
        assert result["integrations"][0]["alternatives"] == ["github-cli"]

    async def test_listing_everything_keeps_every_sibling(self, seams: _Seams) -> None:
        seams.mine = [_mine("github"), _mine("github-cli")]

        result = await find_integrations(USER, "")

        assert sorted(hit["id"] for hit in result["integrations"]) == ["github", "github-cli"]
