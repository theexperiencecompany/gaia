"""The integration catalog's lookups: tool slug to integration, Composio providers, catalog cache."""

from collections.abc import Iterator
import inspect
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.agents.core.subagents.registry import all_subagents, get_subagent_by_id
from app.config import oauth_config
from app.config.oauth_config import (
    CatalogCached,
    all_integrations,
    get_composio_integrations_by_provider,
    get_integration_by_id,
    get_integration_by_tool_slug,
    get_integration_by_toolkit,
    instance_catalog_version,
    known_integrations,
    set_instance_integrations,
    set_user_toolkit_integrations,
)
from app.models.composio_toolkit_models import ToolkitRecord
from app.models.mcp_config import ComposioConfig, SubAgentConfig
from app.models.oauth_models import OAuthIntegration
from app.services.composio.instance_toolkits import build_toolkit_integration


def _integration(integration_id: str, toolkit: str | None) -> SimpleNamespace:
    composio = SimpleNamespace(toolkit=toolkit) if toolkit is not None else None
    return SimpleNamespace(id=integration_id, composio_config=composio)


@pytest.mark.unit
class TestGetIntegrationByToolSlug:
    @pytest.mark.parametrize(
        ("slug", "integration_id"),
        [
            ("GMAIL_SEND_EMAIL", "gmail"),
            ("GOOGLECALENDAR_EVENTS_LIST", "googlecalendar"),
            ("GOOGLE_MAPS_GEOCODE", "google_maps"),
        ],
    )
    def test_a_slug_resolves_to_its_toolkits_integration(
        self, slug: str, integration_id: str
    ) -> None:
        integration = get_integration_by_tool_slug(slug)
        assert integration is not None
        assert integration.id == integration_id

    @pytest.mark.parametrize("slug", ["GMAILBOX_SEND", "GMAIL", "web_search", ""])
    def test_a_slug_without_a_toolkit_prefix_resolves_to_nothing(self, slug: str) -> None:
        assert get_integration_by_tool_slug(slug) is None

    # Case differs so the longest toolkit is not also the greatest string.
    @pytest.mark.parametrize("order", [("google", "GOOGLE_MAPS"), ("GOOGLE_MAPS", "google")])
    def test_the_longest_toolkit_claims_a_slug_both_prefix(self, order: tuple[str, str]) -> None:
        integrations = [_integration("no_composio", None)] + [
            _integration(toolkit, toolkit) for toolkit in order
        ]
        with patch.object(oauth_config, "OAUTH_INTEGRATIONS", integrations):
            maps = get_integration_by_tool_slug("GOOGLE_MAPS_GEOCODE")
            search = get_integration_by_tool_slug("GOOGLE_SEARCH")

        assert maps is not None
        assert maps.id == "GOOGLE_MAPS"
        assert search is not None
        assert search.id == "google"


_ATTIO = ToolkitRecord(
    slug="attio", name="Attio", description="CRM", category="crm", auth_scheme="OAUTH2"
)


@pytest.fixture
def instance_attio() -> Iterator[None]:
    set_instance_integrations([build_toolkit_integration(_ATTIO, origin="instance")])
    yield
    set_instance_integrations([])


@pytest.mark.unit
class TestCatalogCached:
    def test_builds_once_until_the_instance_set_changes_or_is_cleared(self) -> None:
        builds: list[int] = []

        def build_count() -> int:
            """Count the builds."""
            builds.append(len(builds))
            return len(builds)

        cached = CatalogCached(build_count)

        assert (cached(), cached()) == (1, 1)
        set_instance_integrations([])
        assert (cached(), cached()) == (2, 2)
        cached.cache_clear()
        assert cached() == 3
        assert len(builds) == 3

    def test_keeps_the_builders_name_and_doc(self) -> None:
        def all_widgets() -> list[str]:
            """Return every widget."""
            return []

        cached = CatalogCached(all_widgets)

        assert vars(cached)["__name__"] == "all_widgets"
        assert cached.__doc__ == "Return every widget."
        assert inspect.unwrap(cached) is all_widgets


@pytest.mark.unit
def test_composio_providers_cover_instance_toolkits_and_skip_mcp_integrations(
    instance_attio: None,
) -> None:
    by_provider = get_composio_integrations_by_provider()

    assert by_provider["attio"].origin == "instance"
    assert by_provider["gmail"].id == "gmail"
    assert "deepwiki" not in by_provider


def _user_toolkit(slug: str, toolkit: str | None = None) -> OAuthIntegration:
    return OAuthIntegration(
        id=slug,
        name=slug.title(),
        description="A user-added toolkit",
        category="productivity",
        provider=slug,
        managed_by="composio",
        origin="user",
        composio_config=ComposioConfig(auth_config_id="ac_user", toolkit=toolkit or slug.upper()),
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name=f"{slug}_agent",
            tool_space=slug,
            domain=slug,
            capabilities="x",
            use_cases="x",
            system_prompt="x",
        ),
    )


@pytest.fixture
def user_toolkit_layer() -> Iterator[None]:
    yield
    set_instance_integrations([])
    set_user_toolkit_integrations([])


@pytest.mark.unit
@pytest.mark.usefixtures("user_toolkit_layer")
class TestUserToolkitLayer:
    def test_resolves_through_every_resolver_but_stays_out_of_the_listed_catalog(self) -> None:
        splitwise = _user_toolkit("splitwise")
        set_user_toolkit_integrations([splitwise])

        assert get_integration_by_id("splitwise") is splitwise
        assert get_integration_by_toolkit("Splitwise") is splitwise
        assert get_integration_by_tool_slug("SPLITWISE_ADD_EXPENSE") is splitwise
        assert get_composio_integrations_by_provider()["splitwise"] is splitwise
        assert splitwise in known_integrations()
        assert splitwise not in all_integrations()

    def test_refuses_a_user_toolkit_shadowing_a_code_integration(self) -> None:
        with pytest.raises(ValueError, match="gmail"):
            set_user_toolkit_integrations([_user_toolkit("gmail")])

    def test_refuses_a_user_toolkit_whose_toolkit_is_a_code_integrations(self) -> None:
        with pytest.raises(ValueError, match="mail"):
            set_user_toolkit_integrations([_user_toolkit("mail", toolkit="GMAIL")])

    def test_refuses_a_user_toolkit_shadowing_an_instance_toolkit(self) -> None:
        set_instance_integrations(
            [_user_toolkit("attio").model_copy(update={"origin": "instance"})]
        )

        with pytest.raises(ValueError, match="attio"):
            set_user_toolkit_integrations([_user_toolkit("attio")])

    def test_a_refused_set_leaves_the_previous_layer_in_place(self) -> None:
        splitwise = _user_toolkit("splitwise")
        set_user_toolkit_integrations([splitwise])

        with pytest.raises(ValueError):
            set_user_toolkit_integrations([_user_toolkit("gmail")])

        assert get_integration_by_id("splitwise") is splitwise

    def test_bumps_the_catalog_version_and_the_subagent_registry_rebuilds(self) -> None:
        before = instance_catalog_version()
        assert get_subagent_by_id("splitwise_agent") is None

        set_user_toolkit_integrations([_user_toolkit("splitwise")])

        assert instance_catalog_version() == before + 1
        assert any(s.id == "splitwise" for s in all_subagents())

    def test_an_admin_enabling_the_same_toolkit_replaces_the_user_definition(self) -> None:
        set_user_toolkit_integrations([_user_toolkit("attio"), _user_toolkit("splitwise")])

        set_instance_integrations(
            [_user_toolkit("attio").model_copy(update={"origin": "instance"})]
        )

        resolved = [i for i in known_integrations() if i.id == "attio"]
        assert [i.origin for i in resolved] == ["instance"]
        assert get_integration_by_id("splitwise") is not None


@pytest.mark.unit
class TestNormalizedIntegrationSlugResolution:
    @pytest.mark.parametrize(
        "raw, expected_id",
        [
            ("google_drive", "googledrive"),
            ("google-drive", "googledrive"),
            ("Google Drive", "googledrive"),
            ("cal_com", "calcom"),
            ("CAL", "calcom"),
            ("google-docs", "googledocs"),
            ("google_sheets", "googlesheets"),
            ("google_calendar", "googlecalendar"),
            ("microsoft-teams", "microsoft_teams"),
        ],
    )
    def test_get_integration_by_id_and_find_by_name_normalize_separators(
        self, raw: str, expected_id: str
    ) -> None:
        from app.config.oauth_config import find_integration_by_name

        by_id = get_integration_by_id(raw)
        by_name = find_integration_by_name(raw)
        assert by_id is not None and by_id.id == expected_id
        assert by_name is not None and by_name.id == expected_id

    def test_separator_only_or_unknown_slug_returns_none(self) -> None:
        assert get_integration_by_id("") is None
        assert get_integration_by_id("___") is None
        assert get_integration_by_id("not_a_real_integration") is None
