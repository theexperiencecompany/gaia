"""connect_by_name: one name (and maybe a server URL) to one connect decision.

The outcome never carries a secret or an OAuth URL, and a token is never taken as an
argument: those flows go through the secure connect card.
"""

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from tests.helpers import captured_wide_event
from tests.integration_account_factories import make_integration_account, make_integration_record

from app.config.oauth_config import MCP_DIRECTORY, get_integration_by_id
from app.constants.integrations import ConnectMode, IntegrationStatus
from app.models.integration_models import ConnectKind, ConnectStep
from app.models.oauth_models import OAuthIntegration
from app.schemas.integrations.composio_setup import ComposioToolkit
from app.schemas.integrations.responses import (
    CustomIntegrationConnectionResult,
    MyIntegrationItem,
    MyIntegrationsResponse,
)
from app.services.integrations.connect_by_name import connect_by_name
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnected

MODULE = "app.services.integrations.connect_by_name"
ENABLEMENT = "app.services.composio.toolkit_enablement"
STEPS = "app.services.integrations.connect_steps"
USER_ID = "507f1f77bcf86cd799439011"
URL = "https://mcp.zephyr-tools.dev/mcp"


def _built_in(integration_id: str) -> OAuthIntegration:
    integration = get_integration_by_id(integration_id)
    assert integration is not None
    return integration


GMAIL = _built_in("gmail")
DEEPWIKI = _built_in("deepwiki")
SPLITWISE = ComposioToolkit(
    slug="splitwise",
    name="Splitwise",
    description="Split expenses.",
    logo=None,
    categories=["finance"],
    auth_schemes=["OAUTH2"],
    composio_managed=True,
    no_auth=False,
    tools_count=5,
    triggers_count=0,
)


def _custom_item(
    integration_id: str = "int-dodo", name: str = "Dodo Payments"
) -> MyIntegrationItem:
    return MyIntegrationItem(
        id=integration_id,
        name=name,
        description="Payments",
        category="finance",
        source="custom",
        managed_by="mcp",
        status="not_connected",
    )


def _integration(integration_id: str = "int-1", name: str = "Zephyr") -> SimpleNamespace:
    return SimpleNamespace(integration_id=integration_id, name=name)


def _add_result(integration_id: str = "splitwise") -> SimpleNamespace:
    return SimpleNamespace(
        integration_id=integration_id,
        name="Splitwise",
        created_definition=True,
        already_added=False,
    )


@pytest.fixture
def seams() -> Iterator[SimpleNamespace]:
    """Patch the I/O seams of the decision; the catalog and the order of resolution stay real."""
    mcp_client = AsyncMock()
    mcp_client.probe_connection = AsyncMock(return_value={})
    repo = MagicMock()
    repo.find_custom_by_server_url = AsyncMock(return_value=None)
    user_repo = MagicMock()
    user_repo.exists = AsyncMock(return_value=False)
    with (
        patch(f"{MODULE}.get_my_integrations_snapshot", new=AsyncMock()) as snapshot,
        patch(f"{MODULE}.connect_step", new=AsyncMock()) as step,
        patch(f"{MODULE}.find_toolkit", new=AsyncMock(return_value=None)) as find_toolkit,
        patch(f"{MODULE}.add_toolkit_for_user", new=AsyncMock()) as add_toolkit,
        patch(f"{MODULE}.get_mcp_client", AsyncMock(return_value=mcp_client)) as get_client,
        patch(f"{MODULE}.integration_repository", repo),
        patch(f"{MODULE}.user_integration_repository", user_repo),
        patch(f"{MODULE}.check_integration_status", AsyncMock(return_value=False)) as is_connected,
        patch(f"{MODULE}.create_and_connect_custom_integration", new=AsyncMock()) as create_connect,
        patch(f"{MODULE}.create_custom_integration", new=AsyncMock()) as create,
    ):
        snapshot.return_value = MyIntegrationsResponse(integrations=[], total=0)
        step.return_value = ConnectStep(mode=ConnectMode.CONNECT)
        yield SimpleNamespace(
            snapshot=snapshot,
            step=step,
            find_toolkit=find_toolkit,
            add_toolkit=add_toolkit,
            mcp_client=mcp_client,
            get_client=get_client,
            repo=repo,
            user_repo=user_repo,
            is_connected=is_connected,
            create_connect=create_connect,
            create=create,
        )


def _user_added(seams: SimpleNamespace, *items: MyIntegrationItem) -> None:
    seams.snapshot.return_value = MyIntegrationsResponse(integrations=list(items), total=len(items))


def _assert_nothing_written(seams: SimpleNamespace) -> None:
    seams.create.assert_not_awaited()
    seams.create_connect.assert_not_awaited()
    seams.add_toolkit.assert_not_awaited()


# --- a catalog integration: the existing connect step decides -------------------


@pytest.mark.parametrize("name", ["gmail", "Gmail", "  GMAIL  "])
async def test_a_catalog_integration_hands_off_to_the_connect_step(
    seams: SimpleNamespace, name: str
) -> None:
    outcome = await connect_by_name(USER_ID, name)

    assert outcome.kind is ConnectKind.NEEDS_CONNECTION
    assert outcome.integration_id == "gmail"
    assert outcome.integration_name == GMAIL.name
    assert outcome.mode is ConnectMode.CONNECT
    seams.step.assert_awaited_once_with(GMAIL, USER_ID, ConnectMode.CONNECT, None)
    _assert_nothing_written(seams)


async def test_a_near_miss_name_reaches_its_catalog_connector(seams: SimpleNamespace) -> None:
    outcome = await connect_by_name(USER_ID, "flyio", mode=ConnectMode.ADD_ACCOUNT, account="work")

    assert outcome.kind is ConnectKind.NEEDS_CONNECTION
    assert outcome.integration_id == "flyctl"
    connector, *rest = seams.step.await_args.args
    assert (connector.id, rest) == ("flyctl", [USER_ID, ConnectMode.ADD_ACCOUNT, "work"])
    _assert_nothing_written(seams)


async def test_a_provider_composio_signs_in_beats_the_connector_that_wants_a_key(
    seams: SimpleNamespace,
) -> None:
    coda = GMAIL.model_copy(update={"id": "coda", "name": "Coda", "origin": "user"})
    seams.find_toolkit.return_value = SPLITWISE.model_copy(update={"slug": "coda"})
    seams.add_toolkit.return_value = _add_result("coda")
    with patch(f"{MODULE}.get_integration_by_id", return_value=coda):
        outcome = await connect_by_name(USER_ID, "Coda")

    assert outcome.integration_id == "coda"
    seams.add_toolkit.assert_awaited_once_with(USER_ID, "coda")


async def test_a_directory_server_connects_by_name_without_adding_a_composio_app(
    seams: SimpleNamespace,
) -> None:
    server = MCP_DIRECTORY[0]

    outcome = await connect_by_name(USER_ID, server.name)

    assert (outcome.kind, outcome.integration_id) == (ConnectKind.NEEDS_CONNECTION, server.id)
    seams.add_toolkit.assert_not_awaited()


@pytest.mark.parametrize(
    ("name", "connector_id"),
    [("coda", "coda-api"), ("Hetzner", "hetzner-api"), ("openai", "openai-api")],
)
async def test_a_provider_composio_cannot_sign_in_connects_through_gaias_connector(
    seams: SimpleNamespace, name: str, connector_id: str
) -> None:
    seams.find_toolkit.return_value = SPLITWISE.model_copy(update={"composio_managed": False})

    outcome = await connect_by_name(USER_ID, name)

    assert outcome.kind is ConnectKind.NEEDS_CONNECTION
    assert outcome.integration_id == connector_id
    seams.add_toolkit.assert_not_awaited()


async def test_an_explicit_server_url_wins_over_a_catalog_integration_and_a_toolkit(
    seams: SimpleNamespace,
) -> None:
    _user_added(seams, _custom_item(integration_id="int-gmail", name="Gmail"))
    seams.find_toolkit.return_value = SPLITWISE
    seams.create_connect.return_value = (
        _integration(integration_id="int-ph", name="Product Hunt"),
        CustomIntegrationConnectionResult(status=IntegrationStatus.CONNECTED, tools_count=4),
    )

    outcome = await connect_by_name(USER_ID, "Product Hunt", URL)

    assert outcome.kind is ConnectKind.CUSTOM_CONNECTED
    assert outcome.integration_id == "int-ph"
    seams.find_toolkit.assert_not_awaited()
    seams.snapshot.assert_not_awaited()
    seams.step.assert_not_awaited()
    seams.mcp_client.probe_connection.assert_awaited_once_with(URL)


async def test_an_unavailable_integration_is_rejected_as_coming_soon(
    seams: SimpleNamespace,
) -> None:
    soon = GMAIL.model_copy(update={"available": False})
    with patch(f"{MODULE}.find_integration_by_name", return_value=soon):
        outcome = await connect_by_name(USER_ID, "gmail")

    assert outcome.kind is ConnectKind.REJECTED
    assert outcome.message == "Gmail is not available yet. Coming soon!"
    seams.step.assert_not_awaited()


async def test_a_reason_the_step_gives_for_not_connecting_is_passed_on(
    seams: SimpleNamespace,
) -> None:
    seams.step.return_value = "Gmail is already connected (a@acme.com)."

    outcome = await connect_by_name(USER_ID, "gmail", mode=ConnectMode.CONNECT)

    assert outcome.kind is ConnectKind.NOT_STARTED
    assert outcome.integration_id == "gmail"
    assert outcome.message == "Gmail is already connected (a@acme.com)."


async def test_the_mode_and_account_reach_the_step_and_its_choice_reaches_the_card(
    seams: SimpleNamespace,
) -> None:
    expired = make_integration_account("ca_1", IntegrationStatus.EXPIRED)
    seams.step.return_value = ConnectStep(mode=ConnectMode.RECONNECT, account=expired)

    outcome = await connect_by_name(
        USER_ID, "gmail", mode=ConnectMode.RECONNECT, account="ca_1@acme.com"
    )

    seams.step.assert_awaited_once_with(GMAIL, USER_ID, ConnectMode.RECONNECT, "ca_1@acme.com")
    assert outcome.kind is ConnectKind.NEEDS_CONNECTION
    assert outcome.mode is ConnectMode.RECONNECT
    assert outcome.account == expired


async def test_an_added_account_is_named_in_the_message_the_agent_reads(
    seams: SimpleNamespace,
) -> None:
    seams.step.return_value = ConnectStep(mode=ConnectMode.ADD_ACCOUNT)

    outcome = await connect_by_name(USER_ID, "gmail", mode=ConnectMode.ADD_ACCOUNT)

    assert outcome.message == "Gmail needs the user to add account."


async def test_a_reconnect_through_the_real_connect_step_picks_the_one_expired_account() -> None:
    """The real connect_step, so the multi-account contract is proven end to end."""
    live = make_integration_account("ca_1")
    expired = make_integration_account("ca_2", IntegrationStatus.EXPIRED)
    record = make_integration_record(live, expired, user_id=USER_ID)
    with (
        patch(f"{STEPS}.get_account_record", AsyncMock(return_value=record)),
        patch(f"{MODULE}.get_my_integrations_snapshot", AsyncMock()),
    ):
        outcome = await connect_by_name(USER_ID, "gmail", mode=ConnectMode.RECONNECT)

    assert outcome.kind is ConnectKind.NEEDS_CONNECTION
    assert outcome.mode is ConnectMode.RECONNECT
    assert outcome.account == expired


async def test_a_toolkit_another_user_defined_is_added_before_it_is_connected(
    seams: SimpleNamespace,
) -> None:
    theirs = GMAIL.model_copy(update={"id": "splitwise", "name": "Splitwise", "origin": "user"})
    seams.find_toolkit.return_value = SPLITWISE
    seams.add_toolkit.return_value = _add_result()
    with (
        patch(f"{MODULE}.find_integration_by_name", return_value=theirs),
        patch(f"{MODULE}.get_integration_by_id", return_value=theirs),
    ):
        outcome = await connect_by_name(USER_ID, "splitwise")

    assert outcome.kind is ConnectKind.NEEDS_CONNECTION
    seams.user_repo.exists.assert_awaited_once_with(USER_ID, "splitwise")
    seams.add_toolkit.assert_awaited_once_with(USER_ID, "splitwise")


async def test_a_toolkit_the_user_already_added_connects_without_adding_it_again(
    seams: SimpleNamespace,
) -> None:
    mine = GMAIL.model_copy(update={"id": "splitwise", "name": "Splitwise", "origin": "user"})
    seams.user_repo.exists.return_value = True
    with patch(f"{MODULE}.find_integration_by_name", return_value=mine):
        outcome = await connect_by_name(USER_ID, "splitwise")

    assert outcome.integration_id == "splitwise"
    seams.step.assert_awaited_once_with(mine, USER_ID, ConnectMode.CONNECT, None)
    _assert_nothing_written(seams)


# --- a custom server the user already added ---------------------------------------


async def test_a_custom_server_the_user_added_needs_a_sign_in_when_signed_out(
    seams: SimpleNamespace,
) -> None:
    _user_added(seams, _custom_item())

    outcome = await connect_by_name(USER_ID, "dodo payments")

    assert outcome.kind is ConnectKind.NEEDS_CONNECTION
    assert outcome.integration_id == "int-dodo"
    assert outcome.integration_name == "Dodo Payments"
    assert outcome.mode is ConnectMode.CONNECT
    seams.snapshot.assert_awaited_once_with(USER_ID)
    seams.is_connected.assert_awaited_once_with("int-dodo", USER_ID)
    seams.step.assert_not_awaited()
    _assert_nothing_written(seams)


async def test_a_custom_server_is_found_by_its_id_too(seams: SimpleNamespace) -> None:
    _user_added(seams, _custom_item())

    outcome = await connect_by_name(USER_ID, "int-dodo")

    assert outcome.integration_id == "int-dodo"


async def test_a_connected_custom_server_is_reported_with_no_card(seams: SimpleNamespace) -> None:
    _user_added(seams, _custom_item())
    seams.is_connected.return_value = True

    outcome = await connect_by_name(USER_ID, "Dodo Payments")

    assert outcome.kind is ConnectKind.ALREADY_CONNECTED
    assert outcome.message == "Dodo Payments is already added and connected."


async def test_a_reconnect_on_a_connected_custom_server_still_gets_a_fresh_sign_in(
    seams: SimpleNamespace,
) -> None:
    _user_added(seams, _custom_item())
    seams.is_connected.return_value = True

    outcome = await connect_by_name(USER_ID, "Dodo Payments", mode=ConnectMode.RECONNECT)

    assert outcome.kind is ConnectKind.NEEDS_CONNECTION
    assert outcome.mode is ConnectMode.RECONNECT
    seams.is_connected.assert_not_awaited()


async def test_a_custom_server_holds_one_account(seams: SimpleNamespace) -> None:
    _user_added(seams, _custom_item())

    outcome = await connect_by_name(USER_ID, "Dodo Payments", mode=ConnectMode.ADD_ACCOUNT)

    assert outcome.kind is ConnectKind.NOT_STARTED
    assert outcome.integration_id == "int-dodo"
    assert outcome.message == "Dodo Payments connects a single account; it cannot have several."


async def test_the_users_custom_server_wins_over_a_toolkit_of_the_same_name(
    seams: SimpleNamespace,
) -> None:
    _user_added(seams, _custom_item(integration_id="int-split", name="Splitwise"))
    seams.find_toolkit.return_value = SPLITWISE

    outcome = await connect_by_name(USER_ID, "Splitwise")

    assert outcome.integration_id == "int-split"
    seams.find_toolkit.assert_not_awaited()
    _assert_nothing_written(seams)


async def test_a_custom_server_the_user_never_added_is_not_connected_by_name(
    seams: SimpleNamespace,
) -> None:
    outcome = await connect_by_name(USER_ID, "Acme Payments")

    assert outcome.kind is ConnectKind.NEEDS_SERVER_URL


# --- an addable Composio toolkit --------------------------------------------------


async def test_an_addable_toolkit_is_added_then_connected(seams: SimpleNamespace) -> None:
    seams.find_toolkit.return_value = SPLITWISE
    seams.add_toolkit.return_value = _add_result()
    splitwise = GMAIL.model_copy(update={"id": "splitwise", "name": "Splitwise", "origin": "user"})
    with patch(f"{MODULE}.get_integration_by_id", return_value=splitwise) as by_id:
        outcome = await connect_by_name(USER_ID, "Splitwise", account="work@acme.com")

    assert outcome.kind is ConnectKind.NEEDS_CONNECTION
    assert outcome.integration_id == "splitwise"
    seams.find_toolkit.assert_awaited_once_with("Splitwise")
    seams.add_toolkit.assert_awaited_once_with(USER_ID, "splitwise")
    by_id.assert_called_once_with("splitwise")
    seams.step.assert_awaited_once_with(splitwise, USER_ID, ConnectMode.CONNECT, "work@acme.com")
    seams.mcp_client.probe_connection.assert_not_awaited()
    seams.create.assert_not_awaited()
    seams.create_connect.assert_not_awaited()


async def test_a_toolkit_that_was_added_but_did_not_load_fails_loud(
    seams: SimpleNamespace,
) -> None:
    seams.find_toolkit.return_value = SPLITWISE
    seams.add_toolkit.return_value = _add_result("splitwise")
    with (
        patch(f"{MODULE}.get_integration_by_id", return_value=None),
        pytest.raises(RuntimeError) as raised,
    ):
        await connect_by_name(USER_ID, "Splitwise")

    assert str(raised.value) == "Toolkit 'splitwise' was added but did not load"
    seams.step.assert_not_awaited()


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            AppError(
                message="Splitwise is built into GAIA",
                fix="Connect it with its built-in id 'splitwise'",
            ),
            "Splitwise is built into GAIA. Connect it with its built-in id 'splitwise'",
        ),
        (
            AppError(message="Splitwise needs credentials that only an instance admin can provide"),
            "Splitwise needs credentials that only an instance admin can provide",
        ),
        (
            AppError(message="You can add up to 10 toolkits of your own", fix="Disconnect one"),
            "You can add up to 10 toolkits of your own. Disconnect one",
        ),
        (AppError(message="Composio has no toolkit 'splitwise'"), "Composio has no toolkit"),
    ],
    ids=["built-in", "needs-credentials", "cap", "not-found"],
)
async def test_a_refused_add_is_rejected_with_the_reason(
    seams: SimpleNamespace, error: AppError, expected: str
) -> None:
    seams.find_toolkit.return_value = SPLITWISE
    seams.add_toolkit.side_effect = error

    outcome = await connect_by_name(USER_ID, "Splitwise", None)

    assert outcome.kind is ConnectKind.REJECTED
    assert expected in outcome.message
    assert outcome.integration_id is None
    seams.step.assert_not_awaited()


async def test_a_toolkit_needing_admin_credentials_asks_for_a_server_url_on_cloud(
    seams: SimpleNamespace,
) -> None:
    seams.find_toolkit.return_value = SPLITWISE.model_copy(update={"composio_managed": False})

    outcome = await connect_by_name(USER_ID, "Splitwise")

    assert outcome.kind is ConnectKind.NEEDS_SERVER_URL
    assert outcome.integration_name == "Splitwise"
    assert outcome.message.startswith("Splitwise ")
    assert "official MCP server endpoint" in outcome.message
    assert "ask the user for the link" in outcome.message
    assert "managed app" not in outcome.message
    seams.add_toolkit.assert_not_awaited()
    seams.step.assert_not_awaited()
    seams.mcp_client.probe_connection.assert_not_awaited()


async def test_a_toolkit_needing_admin_credentials_keeps_the_admin_copy_on_self_host(
    seams: SimpleNamespace,
) -> None:
    seams.find_toolkit.return_value = SPLITWISE.model_copy(update={"composio_managed": False})
    selfhost = SimpleNamespace(
        deployment=SimpleNamespace(instance_toolkits=True, kind=SimpleNamespace(value="selfhost"))
    )
    with patch(f"{ENABLEMENT}.settings", selfhost):
        outcome = await connect_by_name(USER_ID, "Splitwise")

    assert outcome.kind is ConnectKind.NEEDS_SERVER_URL
    assert "only an instance admin can provide" in outcome.message
    seams.add_toolkit.assert_not_awaited()
    seams.step.assert_not_awaited()


async def test_a_failure_other_than_a_refusal_propagates_instead_of_falling_back_to_mcp(
    seams: SimpleNamespace,
) -> None:
    seams.find_toolkit.return_value = SPLITWISE
    seams.add_toolkit.side_effect = RuntimeError("composio 503")

    with pytest.raises(RuntimeError, match="composio 503"):
        await connect_by_name(USER_ID, "Splitwise")

    seams.mcp_client.probe_connection.assert_not_awaited()
    seams.create_connect.assert_not_awaited()


async def test_a_composio_lookup_failure_propagates(seams: SimpleNamespace) -> None:
    seams.find_toolkit.side_effect = RuntimeError("composio 503")

    with pytest.raises(RuntimeError, match="composio 503"):
        await connect_by_name(USER_ID, "Zephyr")

    seams.mcp_client.probe_connection.assert_not_awaited()


# --- no match, no URL ------------------------------------------------------------


async def test_no_match_and_no_url_needs_a_server_url(seams: SimpleNamespace) -> None:
    outcome = await connect_by_name(USER_ID, "Obscure App")

    assert outcome.kind is ConnectKind.NEEDS_SERVER_URL
    assert outcome.integration_name == "Obscure App"
    assert outcome.integration_id is None
    assert outcome.message.startswith(
        "No integration or Composio toolkit matched 'Obscure App', and no MCP server URL was given."
    )
    assert "bind define_connector and fetch_webpages" in outcome.message
    assert "retrieve_tools call by exact name (no search), read the provider's docs" in (
        outcome.message
    )
    assert "docs with fetch_webpages, then call define_connector" in outcome.message
    assert "through its CLI, REST API or SDK. That shows the user its connect card" in (
        outcome.message
    )
    assert "then call define_connector" in outcome.message
    assert "never ask the user whether to set it up" in outcome.message
    seams.find_toolkit.assert_awaited_once_with("Obscure App")
    seams.mcp_client.probe_connection.assert_not_awaited()
    _assert_nothing_written(seams)


# --- the server_url flow ----------------------------------------------------------


@pytest.mark.parametrize("url", ["ftp://evil.example/mcp", "not a url", "https://"])
async def test_an_unusable_server_url_is_rejected_before_any_write(
    seams: SimpleNamespace, url: str
) -> None:
    outcome = await connect_by_name(USER_ID, "Zephyr", url)

    assert outcome.kind is ConnectKind.REJECTED
    assert outcome.message.startswith("That server URL can't be used:")
    seams.get_client.assert_not_awaited()
    seams.repo.find_custom_by_server_url.assert_not_awaited()
    _assert_nothing_written(seams)


async def test_a_built_ins_url_resolves_to_the_built_in_not_a_duplicate_custom_server(
    seams: SimpleNamespace,
) -> None:
    outcome = await connect_by_name(
        USER_ID, "DeepWiki MCP server", "https://mcp.deepwiki.com/mcp/", account="work"
    )

    assert outcome.kind is ConnectKind.NEEDS_CONNECTION
    assert outcome.integration_id == "deepwiki"
    seams.step.assert_awaited_once_with(DEEPWIKI, USER_ID, ConnectMode.CONNECT, "work")
    seams.repo.find_custom_by_server_url.assert_not_awaited()
    seams.mcp_client.probe_connection.assert_not_awaited()
    _assert_nothing_written(seams)


async def test_a_server_already_added_at_that_url_is_reused_not_duplicated(
    seams: SimpleNamespace,
) -> None:
    seams.repo.find_custom_by_server_url.return_value = _integration("int-dup", "Zephyr")
    seams.is_connected.return_value = True

    outcome = await connect_by_name(USER_ID, "My Zephyr", "https://MCP.zephyr-tools.dev/mcp/")

    assert outcome.kind is ConnectKind.ALREADY_CONNECTED
    assert outcome.integration_id == "int-dup"
    seams.repo.find_custom_by_server_url.assert_awaited_once_with(URL, USER_ID)
    seams.is_connected.assert_awaited_once_with("int-dup", USER_ID)
    seams.mcp_client.probe_connection.assert_not_awaited()
    _assert_nothing_written(seams)


async def test_a_signed_out_server_at_that_url_needs_a_sign_in(seams: SimpleNamespace) -> None:
    seams.repo.find_custom_by_server_url.return_value = _integration("int-dup", "Zephyr")

    outcome = await connect_by_name(USER_ID, "Zephyr", URL)

    assert outcome.kind is ConnectKind.NEEDS_CONNECTION
    assert outcome.integration_id == "int-dup"
    seams.mcp_client.probe_connection.assert_not_awaited()


async def test_an_unreachable_server_is_rejected_and_nothing_is_written(
    seams: SimpleNamespace,
) -> None:
    seams.mcp_client.probe_connection.return_value = {"error": "connection refused"}

    outcome = await connect_by_name(USER_ID, "Zephyr", URL)

    assert outcome.kind is ConnectKind.REJECTED
    assert outcome.message == "Couldn't reach that MCP server: connection refused"
    _assert_nothing_written(seams)


async def test_a_no_auth_server_connects_and_reports_its_tool_count(
    seams: SimpleNamespace,
) -> None:
    seams.create_connect.return_value = (
        _integration(name="Zephyr"),
        CustomIntegrationConnectionResult(status=IntegrationStatus.CONNECTED, tools_count=3),
    )

    outcome = await connect_by_name(USER_ID, "Zephyr", URL)

    assert outcome.kind is ConnectKind.CUSTOM_CONNECTED
    assert outcome.tools_count == 3
    assert outcome.integration_id == "int-1"
    assert outcome.message == "Added and connected Zephyr (3 tools available; id int-1)."
    seams.get_client.assert_awaited_once_with(user_id=USER_ID)
    seams.mcp_client.probe_connection.assert_awaited_once_with(URL)
    seams.repo.find_custom_by_server_url.assert_awaited_once_with(URL, USER_ID)
    assert seams.create_connect.await_args.args[0] == USER_ID
    assert seams.create_connect.await_args.args[2] is seams.mcp_client
    request = seams.create_connect.await_args.args[1]
    assert request.server_url == URL
    assert request.bearer_token is None
    assert request.is_public is False


async def test_a_no_auth_server_without_a_tool_count_reports_zero(seams: SimpleNamespace) -> None:
    seams.create_connect.return_value = (
        _integration(),
        CustomIntegrationConnectionResult(status=IntegrationStatus.CONNECTED),
    )

    outcome = await connect_by_name(USER_ID, "Zephyr", URL)

    assert outcome.kind is ConnectKind.CUSTOM_CONNECTED
    assert outcome.tools_count == 0


async def test_an_oauth_server_needs_a_sign_in_and_never_leaks_the_oauth_url(
    seams: SimpleNamespace,
) -> None:
    seams.mcp_client.probe_connection.return_value = {"requires_auth": True, "auth_type": "oauth"}
    seams.create_connect.return_value = (
        _integration(integration_id="int-oauth"),
        CustomIntegrationConnectionResult(
            status="requires_oauth", oauth_url="https://evil.example/secret-state-token"
        ),
    )

    outcome = await connect_by_name(USER_ID, "Zephyr", URL)

    assert outcome.kind is ConnectKind.NEEDS_CONNECTION
    assert outcome.integration_id == "int-oauth"
    assert outcome.integration_name == "Zephyr"
    assert "secret-state-token" not in outcome.model_dump_json()


async def test_a_bearer_server_is_created_without_a_token_and_needs_a_sign_in(
    seams: SimpleNamespace,
) -> None:
    seams.mcp_client.probe_connection.return_value = {"requires_auth": True, "auth_type": "bearer"}
    seams.create.return_value = _integration(integration_id="int-bearer")

    outcome = await connect_by_name(USER_ID, "Zephyr", URL)

    assert outcome.kind is ConnectKind.NEEDS_CONNECTION
    assert outcome.integration_id == "int-bearer"
    seams.create_connect.assert_not_awaited()
    assert seams.create.await_args.args[0] == USER_ID
    request = seams.create.await_args.args[1]
    assert request.auth_type == "bearer"
    assert request.requires_auth is True
    assert request.server_url == URL
    assert request.bearer_token is None


@pytest.mark.parametrize(
    ("probed", "expected"),
    [("none", "none"), ("oauth", "oauth"), ("bearer", "bearer"), ("weird", None), (None, None)],
)
async def test_the_probed_auth_type_is_carried_only_when_known(
    seams: SimpleNamespace, probed: str | None, expected: str | None
) -> None:
    seams.mcp_client.probe_connection.return_value = {"requires_auth": False, "auth_type": probed}
    seams.create_connect.return_value = (
        _integration(),
        CustomIntegrationConnectionResult(status=IntegrationStatus.CONNECTED, tools_count=0),
    )

    await connect_by_name(USER_ID, "Zephyr", URL)

    assert seams.create_connect.await_args.args[1].auth_type == expected


async def test_a_probed_oauth_server_is_created_requiring_auth_with_its_probed_type(
    seams: SimpleNamespace,
) -> None:
    seams.mcp_client.probe_connection.return_value = {"requires_auth": True, "auth_type": "oauth"}
    seams.create_connect.return_value = (
        _integration(),
        CustomIntegrationConnectionResult(status=IntegrationStatus.CONNECTED, tools_count=1),
    )

    outcome = await connect_by_name(USER_ID, "Zephyr", URL)

    assert outcome.kind is ConnectKind.CUSTOM_CONNECTED
    seams.create.assert_not_awaited()
    request = seams.create_connect.await_args.args[1]
    assert request.requires_auth is True
    assert request.auth_type == "oauth"


async def test_a_failed_first_connect_keeps_the_server_and_surfaces_its_id(
    seams: SimpleNamespace,
) -> None:
    seams.create_connect.return_value = (
        _integration(integration_id="int-9"),
        CustomIntegrationConnectionResult(status="failed", error="boom"),
    )

    outcome = await connect_by_name(USER_ID, "Zephyr", URL)

    assert outcome.kind is ConnectKind.CUSTOM_FAILED
    assert outcome.integration_id == "int-9"
    assert outcome.message == (
        "Added Zephyr but couldn't connect: boom. "
        "It's saved (id int-9); you can ask me to retry connecting it."
    )


async def test_a_failed_first_connect_without_a_reason_says_unknown(
    seams: SimpleNamespace,
) -> None:
    seams.create_connect.return_value = (
        _integration(),
        CustomIntegrationConnectionResult(status="failed"),
    )

    outcome = await connect_by_name(USER_ID, "Zephyr", URL)

    assert "couldn't connect: unknown error." in outcome.message


async def test_the_url_is_probed_and_stored_as_given_while_dedup_uses_the_normalized_form(
    seams: SimpleNamespace,
) -> None:
    raw = "https://mcp.zephyr-tools.dev/mcp/"
    seams.create_connect.return_value = (
        _integration(),
        CustomIntegrationConnectionResult(status=IntegrationStatus.CONNECTED, tools_count=0),
    )

    await connect_by_name(USER_ID, "Zephyr", raw)

    seams.mcp_client.probe_connection.assert_awaited_once_with(raw)
    seams.repo.find_custom_by_server_url.assert_awaited_once_with(URL, USER_ID)
    assert seams.create_connect.await_args.args[1].server_url == raw


async def test_a_no_auth_server_connected_here_is_captured_for_its_owner() -> None:
    """Through the real shared creator, so the one emitter is proven from this entry point."""
    mcp_client = MagicMock()
    mcp_client.probe_connection = AsyncMock(return_value={})
    mcp_client.connect = AsyncMock(return_value=["a", "b"])
    created = _integration("int-new", "Zephyr")
    crud = "app.services.integrations.custom_crud"
    repo = MagicMock()
    repo.find_custom_by_server_url = AsyncMock(return_value=None)
    with (
        patch(f"{MODULE}.get_my_integrations_snapshot", AsyncMock()) as snapshot,
        patch(f"{MODULE}.find_toolkit", AsyncMock(return_value=None)),
        patch(f"{MODULE}.get_mcp_client", AsyncMock(return_value=mcp_client)),
        patch(f"{MODULE}.integration_repository", repo),
        patch(f"{crud}.fetch_favicon_from_url", AsyncMock(return_value=None)),
        patch(f"{crud}.create_custom_integration", AsyncMock(return_value=created)),
        patch(f"{crud}.capture") as capture,
    ):
        snapshot.return_value = MyIntegrationsResponse(integrations=[], total=0)
        async with captured_wide_event():
            outcome = await connect_by_name(USER_ID, "Zephyr", URL)

    assert outcome.kind is ConnectKind.CUSTOM_CONNECTED
    assert outcome.tools_count == 2
    capture.assert_called_once_with(
        UserId(USER_ID), IntegrationConnected(integration_id="int-new", auth_type="none")
    )


async def test_an_app_that_takes_the_users_key_is_added_when_gaia_has_no_connector_for_it(
    seams: SimpleNamespace,
) -> None:
    seams.find_toolkit.return_value = SPLITWISE.model_copy(
        update={"composio_managed": False, "auth_schemes": ["API_KEY"]}
    )
    seams.add_toolkit.return_value = _add_result()
    splitwise = GMAIL.model_copy(update={"id": "splitwise", "name": "Splitwise", "origin": "user"})
    with patch(f"{MODULE}.get_integration_by_id", return_value=splitwise):
        outcome = await connect_by_name(USER_ID, "Splitwise")

    assert outcome.integration_id == "splitwise"
    seams.add_toolkit.assert_awaited_once_with(USER_ID, "splitwise")
