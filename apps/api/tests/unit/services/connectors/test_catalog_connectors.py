"""A catalog connector takes the same path as one the agent defined, for every user, with no draft."""

from collections.abc import Iterator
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
from app.services.connectors.commands import plan_call
from app.services.connectors.connect import connect_connector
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

USER_ID = "507f1f77bcf86cd799439011"
ACTIVATION = "app.agents.core.subagents.integration_activation"
CONNECT = "app.services.connectors.connect"


@pytest.fixture
def fresh_catalog_build() -> Iterator[None]:
    """Build the catalog inside this test, not from a build an earlier test cached."""
    build_integrations_config.cache_clear()
    yield
    build_integrations_config.cache_clear()


async def test_any_user_loads_a_catalog_connector_without_touching_the_database() -> None:
    repo = MagicMock(get_custom=AsyncMock(return_value=None))
    with patch("app.services.integrations.integration_resolver.integration_repository", repo):
        doc, spec = await load_connector(USER_ID, "resend")

    assert (doc.integration_id, doc.source, spec.provider_domain) == (
        "resend",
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


async def test_a_catalog_connector_resolves_to_a_connector_target() -> None:
    target = await get_integration_target("Resend")

    assert target == ConnectorTarget(id="resend", name="Resend", source="platform")


async def test_activating_an_unconnected_catalog_connector_shows_the_connect_card() -> None:
    target = await get_integration_target("resend")
    assert isinstance(target, ConnectorTarget)
    card = AsyncMock(return_value="connect card shown")
    with (
        patch(f"{ACTIVATION}.check_user_has_integration", AsyncMock(return_value=False)),
        patch(f"{ACTIVATION}.connection_approves", AsyncMock(return_value=False)),
        patch(f"{ACTIVATION}.request_integration_connection", card),
    ):
        reply = await _activate_connector(target, USER_ID)

    assert reply == "connect card shown"
    assert card.await_args.args == ("resend", "Resend", USER_ID)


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
        "GAIA already ships a connector for resend.com: 'resend' (Resend), 'resend-sdk' "
        "(Resend Python SDK). Connect it with connect_integration instead of defining one."
    )
    save.assert_not_awaited()


@pytest.mark.usefixtures("fresh_catalog_build")
def test_the_catalog_lists_each_connector_with_its_connect_card() -> None:
    [item] = [i for i in build_integrations_config().integrations if i.id == "resend"]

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
    doc, spec = await load_connector(USER_ID, "resend")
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
            MagicMock(set_approved_connector=AsyncMock()),
        ),
        patch(f"{CONNECT}.run_with_credential", AsyncMock(return_value=verified)),
        patch.object(ConnectorCredentialStore, "store", store_credential),
        patch(f"{CONNECT}.save_accounts", AsyncMock()),
        patch(f"{CONNECT}.publish_connected", AsyncMock()),
        patch(f"{CONNECT}.invalidate_user_integration_caches", AsyncMock()),
        patch(f"{CONNECT}.integration_repository", repo),
        patch(f"{CONNECT}.capture"),
    ):
        response = await connect_connector(USER_ID, "resend", {"api_key": "re_key"})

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
        "Not saved: terraform has no arm64 build; vault has no arm64 build. List one binary "
        "package per arch (GAIA Cloud runs amd64, a self-host box may be arm64), or install it "
        "with npm or pip."
    )
    save.assert_not_awaited()


async def test_a_guessed_provider_name_resolves_to_the_one_catalog_connector() -> None:
    with patch(
        "app.agents.core.subagents.integration_target.integration_repository",
        MagicMock(find_by_id_prefix_or_name=AsyncMock(return_value=None)),
    ):
        target = await get_integration_target("vercel")

    assert target == ConnectorTarget(id="vercel-cli", name="Vercel CLI", source="platform")


async def test_a_guessed_provider_with_several_connectors_lists_every_one() -> None:
    with patch(
        "app.agents.core.subagents.integration_target.integration_repository",
        MagicMock(find_by_id_prefix_or_name=AsyncMock(return_value=None)),
    ):
        load = await load_integration("openai", {"user_id": USER_ID}, [])

    assert load.text == (
        "Unknown integration 'openai'. GAIA ships: 'openai-api' (OpenAI API), "
        "'openai-sdk' (OpenAI Python SDK)."
    )


async def _listed_resend_status(approved: ConnectorSpec) -> IntegrationStatus:
    record = UserIntegrationDocument(
        user_id=USER_ID,
        integration_id="resend",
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
    ):
        [listed] = (await get_user_integrations(USER_ID)).integrations
    return listed.status


async def test_a_catalog_spec_edit_asks_every_connected_user_to_approve_it_again() -> None:
    _, spec = await load_connector(USER_ID, "resend")

    before_the_edit = spec.model_copy(update={"capability": "What Resend did before the edit"})

    assert await _listed_resend_status(before_the_edit) is IntegrationStatus.EXPIRED
    assert await _listed_resend_status(spec) is IntegrationStatus.CONNECTED


@pytest.mark.usefixtures("fresh_catalog_build")
def test_a_catalog_connect_card_names_no_command_gaia_vouches_for_it() -> None:
    [item] = [i for i in build_integrations_config().integrations if i.id == "resend"]

    assert item.connector is not None
    assert (item.connector.command, item.connector.installs) == (None, [])


# Commands that print stored secret values: reading them must ask first.
_SECRET_PRINTING = {
    "heroku-cli": {"config"},
    "doppler-cli": {"secrets get"},
    "railway-cli": {"variable list", "variable ls", "variables list", "variables ls"},
    "aws-cli": {"lambda get-function"},
    "wrangler": {"kv key get"},
}


@pytest.mark.parametrize(("connector_id", "printing"), _SECRET_PRINTING.items())
def test_no_command_that_prints_secret_values_is_a_free_read(
    connector_id: str, printing: set[str]
) -> None:
    row = next(row for row in CLI_CONNECTORS if row.id == connector_id)
    assert not printing & set(row.spec["risk"]["read_commands"])


# Who am I and what state is it in: each catalog CLI answers these without asking first.
_IDENTITY_AND_STATUS = [
    ("github-cli", ["auth", "status"]),
    ("stripe-cli", ["whoami"]),
    ("stripe-cli", ["version"]),
    ("vercel-cli", ["whoami"]),
    ("wrangler", ["whoami"]),
    ("flyctl", ["auth", "whoami"]),
    ("flyctl", ["version"]),
    ("supabase-cli", ["whoami"]),
    ("supabase-cli", ["status"]),
    ("supabase-cli", ["services"]),
    ("aws-cli", ["sts", "get-caller-identity"]),
    ("aws-cli", ["configure", "list"]),
    ("doppler-cli", ["me"]),
    ("railway-cli", ["whoami"]),
    ("heroku-cli", ["auth:whoami"]),
]


@pytest.mark.parametrize(("connector_id", "argv"), _IDENTITY_AND_STATUS)
def test_an_identity_or_status_command_is_a_read_that_asks_nothing(
    connector_id: str, argv: list[str]
) -> None:
    row = next(row for row in CLI_CONNECTORS if row.id == connector_id)

    assert not plan_call(parse_connector_spec(row.spec), argv).writes
