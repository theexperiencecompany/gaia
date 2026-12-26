"""The connector catalog's contract: every shipped spec can connect, verify read-only and name the account."""

import pytest

from app.config.connector_catalog import CONNECTOR_CATALOG, _entry as catalog_entry
from app.config.connector_catalog.row import CatalogRow
from app.config.oauth_config import OAUTH_INTEGRATIONS, get_integration_by_id
from app.models.connector_auth import AuthKind
from app.models.connector_models import (
    ConnectorKind,
    ConnectorSpec,
)
from app.models.connector_packages import (
    PackageManager,
)
from app.models.oauth_models import OAuthIntegration
from app.services.connectors.commands import plan_call
from app.services.connectors.connect import extract_identity
from tests.connector_factories import make_connector_spec

_IDS = [entry.id for entry in CONNECTOR_CATALOG]


def _entry(connector_id: str) -> OAuthIntegration:
    entry = get_integration_by_id(connector_id)
    assert entry is not None
    return entry


def _spec(connector_id: str) -> ConnectorSpec:
    spec = _entry(connector_id).connector_config
    assert spec is not None
    return spec


def test_catalog_ids_are_unique_across_every_platform_integration() -> None:
    ids = [integration.id for integration in OAUTH_INTEGRATIONS]

    assert len(ids) == len(set(ids))
    assert set(_IDS) <= set(ids)


@pytest.mark.parametrize("connector_id", _IDS)
def test_a_catalog_connector_is_a_bearer_platform_integration(connector_id: str) -> None:
    entry = _entry(connector_id)

    assert entry.managed_by == "connector"
    assert entry.auth_type == "bearer"
    assert entry.requires_auth
    assert entry.icon_url


# A provider's bare name belongs to Composio's integration for it: sharing one id would take over
# the connection of every user who already added that.
_NAMED_AFTER_THEIR_TOOL = {"flyctl"}


@pytest.mark.parametrize("connector_id", sorted(set(_IDS) - _NAMED_AFTER_THEIR_TOOL))
def test_a_connector_id_can_never_be_a_composio_toolkit_slug(connector_id: str) -> None:
    # No Composio slug has a hyphen (2,591 of them on 2026-12-22).
    assert "-" in connector_id


@pytest.mark.parametrize("connector_id", _IDS)
def test_every_catalog_connector_offers_a_key_whose_card_links_to_where_it_is_made(
    connector_id: str,
) -> None:
    key = _spec(connector_id).key

    assert key is not None
    assert key.token_url is not None
    assert key.token_url.startswith("https://")


_KEY_ONLY_CLIS = {"aws-cli"}
_CLI_IDS = [i for i in _IDS if _spec(i).kind is ConnectorKind.CLI]


@pytest.mark.parametrize("connector_id", _CLI_IDS)
def test_a_catalog_cli_offers_its_own_login_first_and_a_key_second(connector_id: str) -> None:
    kinds = [method.kind for method in _spec(connector_id).auth]

    expected = (
        [AuthKind.KEY] if connector_id in _KEY_ONLY_CLIS else [AuthKind.CLI_LOGIN, AuthKind.KEY]
    )
    assert kinds == expected


# No call these providers refuse a bad key on says whose key it is, so the card says "your account".
_NAMES_NO_ACCOUNT = {
    "anthropic-api",
    "assemblyai-api",
    "attio-api",
    "axiom-api",
    "better-stack-api",
    "bunny-api",
    "chargebee-api",
    "easypost-api",
    "fathom-api",
    "finnhub-api",
    "mistral-api",
    "openrouter-api",
    "paddle-api",
    "pagerduty-api",
    "readwise-api",
    "tailscale-api",
    "umami-api",
    "zendesk-api",
}


@pytest.mark.parametrize("connector_id", _IDS)
def test_the_verify_call_names_the_account_where_the_provider_can(connector_id: str) -> None:
    identity = _spec(connector_id).verify.identity

    assert bool(identity.json_path or identity.regex) is (connector_id not in _NAMES_NO_ACCOUNT)


# Response bodies from Cloudflare's API reference for the two read-only calls a token can verify with.
_CLOUDFLARE_REPLIES = {
    ("GET", "/user/tokens/verify"): (
        '{"success":true,"errors":[],"result":'
        '{"id":"ed17574386854bf78a67040be0a770b0","status":"active"}}'
    ),
    ("GET", "/accounts"): (
        '{"success":true,"errors":[],"result":'
        '[{"id":"023e105f4ecef8ad9ca31a8372d0c353","name":"Heygaia","type":"standard"}]}'
    ),
}


def test_cloudflare_names_the_account_not_the_token_id() -> None:
    verify = _spec("cloudflare-api").verify

    reply = _CLOUDFLARE_REPLIES[(verify.args[0], verify.args[1])]

    assert extract_identity(verify.identity, reply) == "Heygaia"


@pytest.mark.parametrize("connector_id", _IDS)
def test_the_verify_and_help_calls_never_ask_for_approval(connector_id: str) -> None:
    spec = _spec(connector_id)
    assert not plan_call(spec, spec.verify.args).is_write
    if spec.kind is ConnectorKind.CLI:
        assert not plan_call(spec, spec.usage.help_args).is_write


# The longest Composio-style one-liner the catalog's cards fit without wrapping twice.
_DESCRIPTION_MAX_CHARS = 90


@pytest.mark.parametrize("connector_id", _IDS)
def test_a_catalog_description_is_one_plain_line(connector_id: str) -> None:
    description = _entry(connector_id).description

    assert len(description) <= _DESCRIPTION_MAX_CHARS
    assert ". " not in description
    assert "GAIA" not in description


def test_no_catalog_connector_installs_by_script() -> None:
    for entry in CONNECTOR_CATALOG:
        assert entry.connector_config is not None
        managers = {package.manager for package in entry.connector_config.install}
        assert PackageManager.SCRIPT not in managers, entry.id


def test_a_catalog_row_that_installs_by_script_is_refused_at_import() -> None:
    spec = make_connector_spec(
        "cli",
        install=[{"manager": "script", "name": "gh", "version": "2.0.0", "commands": ["true"]}],
    ).model_dump(mode="json")

    with pytest.raises(ValueError) as refused:
        catalog_entry(CatalogRow("gh-script", "GitHub", spec))

    assert str(refused.value) == (
        "catalog connector 'gh-script' installs by script: pin a package GAIA can lock or checksum"
    )
    assert catalog_entry(CatalogRow("gh-plain", "GitHub", {**spec, "install": []})).id == "gh-plain"


@pytest.mark.parametrize(
    ("connector_id", "category"),
    [("attio-api", "sales"), ("toggl-api", "tasks"), ("github-cli", "developer")],
)
def test_a_connector_is_listed_under_what_it_is_for(connector_id: str, category: str) -> None:
    assert _entry(connector_id).category == category
