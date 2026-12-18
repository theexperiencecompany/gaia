"""Lookups over the integration catalog: MCP endpoint and id/name/short-name resolution."""

from collections.abc import Iterator

import pytest

from app.config.oauth_config import (
    find_integration_by_name,
    get_integration_by_server_url,
    set_user_toolkit_integrations,
)
from app.models.mcp_config import ComposioConfig, SubAgentConfig
from app.models.oauth_models import OAuthIntegration


@pytest.fixture
def user_toolkit_layer() -> Iterator[None]:
    yield
    set_user_toolkit_integrations([])


@pytest.mark.unit
class TestGetIntegrationByServerUrl:
    @pytest.mark.parametrize(
        "url",
        [
            "https://mcp.deepwiki.com/mcp",
            "https://mcp.deepwiki.com/mcp/",
            "HTTPS://MCP.DeepWiki.com/mcp",
        ],
    )
    def test_a_builtin_mcp_endpoint_finds_its_integration(self, url: str) -> None:
        integration = get_integration_by_server_url(url)

        assert integration is not None
        assert integration.id == "deepwiki"

    @pytest.mark.regression
    def test_the_plain_posthog_url_finds_the_split_mode_integration(self) -> None:
        integration = get_integration_by_server_url("https://mcp.posthog.com/mcp")

        assert integration is not None
        assert integration.id == "posthog"

    def test_an_unknown_endpoint_finds_nothing(self) -> None:
        assert get_integration_by_server_url("https://mcp.example.com/mcp") is None


@pytest.mark.unit
class TestFindIntegrationByName:
    @pytest.mark.parametrize(
        "name",
        ["googlecalendar", "GoogleCalendar", "Google Calendar", " google calendar ", "CALENDAR"],
    )
    def test_matches_id_name_or_short_name_ignoring_case(self, name: str) -> None:
        integration = find_integration_by_name(name)

        assert integration is not None
        assert integration.id == "googlecalendar"

    def test_an_unknown_name_finds_nothing(self) -> None:
        assert find_integration_by_name("no-such-integration") is None

    def test_an_empty_name_finds_nothing(self) -> None:
        assert find_integration_by_name("  ") is None

    @pytest.mark.usefixtures("user_toolkit_layer")
    def test_a_user_added_toolkit_is_found_by_name(self) -> None:
        splitwise = OAuthIntegration(
            id="splitwise",
            name="Splitwise",
            description="A user-added toolkit",
            category="productivity",
            provider="splitwise",
            managed_by="composio",
            origin="user",
            composio_config=ComposioConfig(auth_config_id="ac_user", toolkit="SPLITWISE"),
            subagent_config=SubAgentConfig(
                has_subagent=True,
                agent_name="splitwise_agent",
                tool_space="splitwise",
                domain="splitwise",
                capabilities="x",
                use_cases="x",
                system_prompt="x",
            ),
        )
        set_user_toolkit_integrations([splitwise])

        assert find_integration_by_name("SPLITWISE") is splitwise
        # No short name: a blank name must not match its absence.
        assert find_integration_by_name("  ") is None
