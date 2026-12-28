"""A catalog connector takes the same path as one the agent defined, for every user, with no draft."""

from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agents.core.subagents.integration_activation import (
    _activate_connector,
    load_integration,
)
from app.agents.core.subagents.integration_target import (
    ConnectorTarget,
    get_integration_target,
)
from app.agents.tools.connector_tools import define_connector
from app.config.connector_catalog.cli import CLI_CONNECTORS
from app.config.oauth_config import get_integration_by_id
from app.constants.integrations import IntegrationStatus
from app.models.connector_cards import (
    CliLoginMethodCard,
    KeyMethodCard,
)
from app.models.connector_models import (
    ConnectorSpec,
    parse_connector_spec,
)
from app.models.integration_models import UserIntegrationDocument
from app.services.connectors.connect import connect_connector
from app.services.connectors.credentials import connection_approves
from app.services.connectors.runner import RunnerKind, RunOutcome
from app.services.connectors.service import (
    ConnectorCallResult,
    ConnectorNotFoundError,
    load_connector,
)
from app.services.integrations.integration_connection_service import build_integrations_config
from app.services.integrations.user_integrations import get_user_integrations
from app.services.mcp.connector_credential_store import ConnectorCredentialStore
from tests.connector_factories import approval_of, make_connector_spec
from tests.helpers import last_await

USER_ID = "507f1f77bcf86cd799439011"
ACTIVATION = "app.agents.core.subagents.integration_activation"
CONNECT = "app.services.connectors.connect"


@pytest.fixture
def fresh_catalog_build() -> Iterator[None]:
    """Build the catalog inside this test, not from a build an earlier test cached."""
    build_integrations_config.cache_clear()
    yield
    build_integrations_config.cache_clear()


@pytest.fixture
def no_custom_integrations() -> Iterator[None]:
    """No user-defined integration carries the name a test guesses."""
    with patch(
        "app.agents.core.subagents.integration_target.integration_repository",
        MagicMock(find_by_id_prefix_or_name=AsyncMock(return_value=None)),
    ):
        yield


async def test_any_user_loads_a_catalog_connector_without_touching_the_database() -> None:
    repo = MagicMock(get_custom=AsyncMock(return_value=None))
    with patch("app.services.integrations.integration_resolver.integration_repository", repo):
        doc, spec = await load_connector(USER_ID, "resend-api")

    assert (doc.integration_id, doc.source, spec.provider_domain) == (
        "resend-api",
        "platform",
        "resend.com",
    )
    repo.get_custom.assert_not_awaited()


async def test_an_unknown_id_is_still_not_found() -> None:
    resolver = "app.services.integrations.integration_resolver"
    repo = MagicMock(get_custom=AsyncMock(return_value=None))
    records = MagicMock(get_for_user=AsyncMock(return_value=None))
    with (
        patch(f"{resolver}.integration_repository", repo),
        patch(f"{resolver}.user_integration_repository", records),
        pytest.raises(ConnectorNotFoundError),
    ):
        await load_connector(USER_ID, "not-a-connector")


@pytest.mark.usefixtures("no_custom_integrations")
async def test_a_catalog_connector_resolves_to_a_connector_target() -> None:
    target = await get_integration_target("Resend-API")

    assert target == ConnectorTarget(id="resend-api", name="Resend API", source="platform")


@pytest.mark.usefixtures("no_custom_integrations")
async def test_activating_an_unconnected_catalog_connector_shows_the_connect_card() -> None:
    target = await get_integration_target("resend-api")
    assert isinstance(target, ConnectorTarget)
    card = AsyncMock(return_value="connect card shown")
    with (
        patch(f"{ACTIVATION}.check_user_has_integration", AsyncMock(return_value=False)),
        patch(f"{ACTIVATION}.connection_approves", AsyncMock(return_value=False)),
        patch(f"{ACTIVATION}.ask_to_connect", card),
    ):
        reply = await _activate_connector(target, USER_ID)

    assert reply == "connect card shown"
    assert last_await(card).args == (USER_ID, "resend-api", "Resend API")


async def test_defining_a_connector_for_a_shipped_provider_points_at_the_catalog() -> None:
    save = AsyncMock()
    with patch("app.agents.tools.connector_tools.save_connector", save):
        reply = await define_connector.ainvoke(
            {
                "name": "Resend",
                "description": "Email API.",
                "spec": make_connector_spec("rest").model_dump(),
            },
            config={"configurable": {"user_id": USER_ID}},
        )

    assert reply == (
        "GAIA already ships a connector for resend.com: 'resend-api' (Resend API). "
        "Connect it with connect_integration instead of defining one."
    )
    save.assert_not_awaited()


@pytest.mark.usefixtures("fresh_catalog_build")
def test_the_catalog_lists_each_connector_with_its_connect_card() -> None:
    [item] = [i for i in build_integrations_config().integrations if i.id == "resend-api"]

    assert item.managed_by == "connector"
    assert item.connector is not None
    assert item.connector.allowed_hosts == ["api.resend.com"]
    [key] = item.connector.methods
    assert isinstance(key, KeyMethodCard)
    assert [field.label for field in key.fields] == ["Resend API key"]
    assert key.token_url == "https://resend.com/api-keys"


def test_a_catalog_cli_card_offers_its_own_login_first_and_names_the_command_gaia_runs() -> None:
    [item] = [i for i in build_integrations_config().integrations if i.id == "github-cli"]

    assert item.connector is not None
    login, key = item.connector.methods
    assert isinstance(login, CliLoginMethodCard)
    assert login.command.startswith("gh auth login")
    assert isinstance(key, KeyMethodCard)


async def test_connecting_a_catalog_connector_never_writes_an_integration_document() -> None:
    doc, spec = await load_connector(USER_ID, "resend-api")
    verified = ConnectorCallResult(
        outcome=RunOutcome.OK,
        is_write=False,
        exit_code=0,
        stdout='{"data":[{"name":"heygaia.io"}]}',
        stderr="",
        failure=None,
        output_capped=False,
        duration_ms=10,
        command="resend",
        runner=RunnerKind.E2B,
    )
    repo = MagicMock(update=AsyncMock())
    store_credential = AsyncMock()
    with (
        patch(f"{CONNECT}.load_connector", AsyncMock(return_value=(doc, spec))),
        patch(
            f"{CONNECT}.user_integration_repository",
            MagicMock(
                set_approved_connector=AsyncMock(), get_for_user=AsyncMock(return_value=None)
            ),
        ),
        patch(f"{CONNECT}.run_with_credential", AsyncMock(return_value=verified)),
        patch.object(ConnectorCredentialStore, "store", store_credential),
        patch(f"{CONNECT}.save_accounts", AsyncMock()),
        patch(f"{CONNECT}.publish_connected", AsyncMock()),
        patch(f"{CONNECT}.invalidate_user_integration_caches", AsyncMock()),
        patch(f"{CONNECT}.integration_repository", repo),
        patch(f"{CONNECT}.capture"),
    ):
        response = await connect_connector(USER_ID, "resend-api", {"api_key": "re_key"})

    assert (response.status, response.account_label) == ("connected", "heygaia.io")
    store_credential.assert_awaited_once()
    repo.update.assert_not_awaited()


def _amd64_binary(name: str) -> dict[str, str]:
    return {
        "manager": "binary",
        "name": name,
        "version": "1.17.2",
        "arch": "amd64",
        "url": f"https://releases.hashicorp.com/{name}_1.17.2_linux_amd64.zip",
        "sha256": "a" * 64,
        "archive_member": name,
    }


async def test_defining_a_binary_with_no_arm64_build_is_refused_before_anything_is_saved() -> None:
    save = AsyncMock()
    spec = make_connector_spec(
        "cli",
        provider_domain="hashicorp.com",
        allowed_hosts=["app.terraform.io"],
        install=[_amd64_binary("terraform"), _amd64_binary("vault")],
    )
    with patch("app.agents.tools.connector_tools.save_connector", save):
        reply = await define_connector.ainvoke(
            {"name": "Terraform", "description": "IaC.", "spec": spec.model_dump()},
            config={"configurable": {"user_id": USER_ID}},
        )

    assert reply == (
        "Error: not saved. terraform has no arm64 build; vault has no arm64 build. List one binary "
        "package per arch (GAIA Cloud runs amd64, a self-host box may be arm64), or install it "
        "with npm or pip."
    )
    save.assert_not_awaited()


@pytest.mark.usefixtures("no_custom_integrations")
async def test_a_guessed_provider_name_resolves_to_the_one_catalog_connector() -> None:
    target = await get_integration_target("doppler")

    assert target == ConnectorTarget(id="doppler-cli", name="Doppler CLI", source="platform")


@pytest.mark.usefixtures("no_custom_integrations")
async def test_a_guessed_provider_with_several_connectors_lists_every_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resend = get_integration_by_id("resend-api")
    assert resend is not None
    command_line = resend.model_copy(update={"id": "resend-cli", "name": "Resend CLI"})
    monkeypatch.setattr(
        "app.services.integrations.catalog_lookup.all_integrations",
        lambda: (resend, command_line),
    )

    load = await load_integration("resend", {"user_id": USER_ID}, [])

    assert load.text == (
        "Unknown integration 'resend'. GAIA ships: 'resend-api' (Resend API), "
        "'resend-cli' (Resend CLI)."
    )


async def _status_after(connector_id: str, approved: ConnectorSpec) -> IntegrationStatus:
    """Return how a connection made to this older spec lists against the one GAIA ships now."""
    record = UserIntegrationDocument(
        user_id=USER_ID,
        integration_id=connector_id,
        status=IntegrationStatus.CONNECTED,
        approved_connector=approval_of(approved),
    )
    module = "app.services.integrations.user_integrations"
    with (
        patch(
            f"{module}.user_integration_repository.list_for_user_newest_first",
            AsyncMock(return_value=[record]),
        ),
        patch(f"{module}.integration_repository.find_by_ids", AsyncMock(return_value=[])),
        patch(f"{module}.user_repository.find_by_ids", AsyncMock(return_value=[])),
        patch(
            "app.services.connectors.credentials.user_integration_repository.get_for_user",
            AsyncMock(return_value=record),
        ),
    ):
        [listed] = (await get_user_integrations(USER_ID)).integrations
        _, shipped = await load_connector(USER_ID, connector_id)
        runs = await connection_approves(USER_ID, connector_id, shipped)
    # The list and the call itself never disagree.
    assert runs is (listed.status is IntegrationStatus.CONNECTED)
    return listed.status


def _changed(connector_id: str, **changes: Any) -> ConnectorSpec:
    integration = get_integration_by_id(connector_id)
    assert integration is not None and integration.connector_config is not None
    return parse_connector_spec({**integration.connector_config.model_dump(), **changes})


def _older_build(connector_id: str) -> list[dict[str, Any]]:
    integration = get_integration_by_id(connector_id)
    assert integration is not None and integration.connector_config is not None
    return [p.model_dump() | {"version": "0.0.1"} for p in integration.connector_config.install]


@pytest.mark.parametrize(
    ("connector_id", "changes"),
    [
        ("github-cli", {"install": _older_build("github-cli")}),
        ("github-cli", {"risk": {"read_commands": ["repo list"]}}),
        ("resend-api", {"capability": "What it said before"}),
        ("resend-api", {"rest": {"base_url": "https://api.resend.com/v0"}}),
        ("resend-api", {"usage": {"guidance": "Older notes"}}),
    ],
)
async def test_updating_a_shipped_connector_signs_nobody_out(
    connector_id: str, changes: dict[str, Any]
) -> None:
    assert await _status_after(connector_id, _changed(connector_id, **changes)) is (
        IntegrationStatus.CONNECTED
    )


def _key_with_another_field(connector_id: str) -> list[dict[str, Any]]:
    integration = get_integration_by_id(connector_id)
    assert integration is not None and integration.connector_config is not None
    assert integration.connector_config.key is not None
    key = integration.connector_config.key.model_dump()
    region = {"name": "region", "label": "Region", "input": "text"}
    return [{**key, "fields": [*key["fields"], region]}]


@pytest.mark.parametrize(
    "changes",
    [
        {"allowed_hosts": ["api.resend.com", "uploads.resend.com"]},
        {"auth": _key_with_another_field("resend-api")},
    ],
)
async def test_a_shipped_connector_that_reaches_or_asks_for_something_new_asks_again(
    changes: dict[str, Any],
) -> None:
    assert await _status_after("resend-api", _changed("resend-api", **changes)) is (
        IntegrationStatus.EXPIRED
    )


@pytest.mark.usefixtures("fresh_catalog_build")
def test_a_catalog_connect_card_names_no_command_gaia_vouches_for_it() -> None:
    [item] = [i for i in build_integrations_config().integrations if i.id == "resend-api"]

    assert item.connector is not None
    assert (item.connector.command, item.connector.installs) == (None, [])


# Commands that print stored secret values: reading them must ask first.
_SECRET_PRINTING = {
    "doppler-cli": {"secrets get"},
    "aws-cli": {"lambda get-function"},
}


@pytest.mark.parametrize(("connector_id", "printing"), _SECRET_PRINTING.items())
def test_no_command_that_prints_secret_values_is_a_free_read(
    connector_id: str, printing: set[str]
) -> None:
    row = next(row for row in CLI_CONNECTORS if row.id == connector_id)
    assert not printing & set(row.spec["risk"]["read_commands"])
