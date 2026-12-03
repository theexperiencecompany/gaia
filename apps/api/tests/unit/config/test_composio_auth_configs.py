"""Refusing Composio project ids that could never connect, and building hosted MCP configs from them."""

import pytest

from app.config import composio_auth_configs
from app.config.composio_auth_configs import check_auth_config_ids
from app.config.oauth_config import OAUTH_INTEGRATIONS
from app.config.settings import settings
from app.constants.mcp import COMPOSIO_MCP_HOST

ORIGIN = "COMPOSIO_AUTH_CONFIG_OVERRIDES"
MCP_ORIGIN = "COMPOSIO_MCP_SERVER_OVERRIDES"


def test_ids_for_composio_integrations_pass() -> None:
    check_auth_config_ids(OAUTH_INTEGRATIONS, {"gmail": "ac_g", "slack": "ac_s"}, origin=ORIGIN)
    check_auth_config_ids(OAUTH_INTEGRATIONS, {}, origin=ORIGIN)


@pytest.mark.parametrize("integration_id", ["gmial", "deepwiki"], ids=["typo", "not_composio"])
def test_an_id_for_no_composio_integration_is_refused(integration_id: str) -> None:
    with pytest.raises(ValueError) as exc:
        check_auth_config_ids(
            OAUTH_INTEGRATIONS, {integration_id: "ac_x", "gmail": "ac_y"}, origin=ORIGIN
        )

    assert str(exc.value) == f"{ORIGIN} names no Composio integration: ['{integration_id}']"


def test_an_empty_auth_config_id_is_refused() -> None:
    with pytest.raises(ValueError) as exc:
        check_auth_config_ids(OAUTH_INTEGRATIONS, {"gmail": "  ", "slack": "ac_s"}, origin=ORIGIN)

    assert str(exc.value) == f"{ORIGIN} has an empty auth config id: ['gmail']"


def _catalog_server_url(integration_id: str) -> str:
    [integration] = [i for i in OAUTH_INTEGRATIONS if i.id == integration_id]
    assert integration.mcp_config is not None
    return integration.mcp_config.server_url


@pytest.mark.regression
def test_an_overridden_hosted_mcp_server_is_reached_on_this_instances_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "COMPOSIO_MCP_SERVER_OVERRIDES", {"yelp": " srv_dev "})

    config = composio_auth_configs.composio_mcp_config("yelp")

    assert config.server_url == f"https://{COMPOSIO_MCP_HOST}/v3/mcp/srv_dev/mcp"


@pytest.mark.parametrize("integration_id", ["hackernews", "yelp"])
def test_without_an_override_the_catalog_reaches_productions_server(
    monkeypatch: pytest.MonkeyPatch, integration_id: str
) -> None:
    monkeypatch.setattr(settings, "COMPOSIO_MCP_SERVER_OVERRIDES", {})

    config = composio_auth_configs.composio_mcp_config(integration_id)

    assert config.server_url == _catalog_server_url(integration_id)


@pytest.mark.parametrize("integration_id", ["gmail", "deepwiki", "yelpp"])
def test_a_server_id_for_no_composio_hosted_mcp_integration_is_refused(
    integration_id: str,
) -> None:
    with pytest.raises(ValueError) as exc:
        composio_auth_configs.check_mcp_server_ids(
            {integration_id: "srv_x", "yelp": "srv_y"}, origin=MCP_ORIGIN
        )

    assert str(exc.value) == (
        f"{MCP_ORIGIN} names no Composio-hosted MCP integration: ['{integration_id}']"
    )


def test_an_empty_mcp_server_id_is_refused() -> None:
    with pytest.raises(ValueError) as exc:
        composio_auth_configs.check_mcp_server_ids(
            {"yelp": "  ", "hackernews": "srv_h"}, origin=MCP_ORIGIN
        )

    assert str(exc.value) == f"{MCP_ORIGIN} has an empty MCP server id: ['yelp']"
