"""A connection is finished only by the person who started it, whichever way in they took."""

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import BackgroundTasks, FastAPI
from httpx import AsyncClient
import pytest

from app.api.v1.dependencies.oauth_dependencies import get_current_user, get_optional_user
from app.config.settings import settings
from app.constants.auth import MOBILE_CONNECT_RETURN_PATH
from app.constants.integrations import AccountConnectOutcome, ConnectEntry
from app.models.integration_models import IntegrationAccount, UserIntegrationDocument
from app.models.oauth_models import ConnectStart
from app.models.user_models import AuthenticatedUser
from app.services.integrations.integration_account_lifecycle import AccountConnected
from app.services.mcp.mcp_token_store import oauth_browser_cookie
from app.services.oauth.oauth_state_service import attach_connected_account, create_oauth_state
from tests.conftest import FAKE_USER

STARTER = FAKE_USER.user_id
CALLBACK = "/api/v1/oauth/composio/callback"
ACCOUNT = "ca_started"
STRANGER = "507f1f77bcf86cd799439099"
HANDBACK = "/api/v1/integrations/connect-handback"


@pytest.fixture(autouse=True)
def check_is_on(monkeypatch: pytest.MonkeyPatch, fake_redis: object) -> None:
    monkeypatch.setattr(settings, "CONNECT_STARTER_CHECK", True)


@pytest.fixture
def recorded() -> Iterator[AsyncMock]:
    """Stand in for recording a connection; awaited only when the callback let it through."""
    account = MagicMock(status="ACTIVE", user_id=STARTER)
    account.auth_config.id = "config1"
    composio = MagicMock()
    composio.get_connected_account_by_id.return_value = account
    connected = AccountConnected(
        account=IntegrationAccount(id="a1", connected_account_id=ACCOUNT, label="ada"),
        primary_changed=True,
        outcome=AccountConnectOutcome.ADDED,
    )
    module = "app.services.oauth.composio_callback"
    with (
        patch(f"{module}.get_composio_service", return_value=composio),
        patch(
            f"{module}.integration_for_auth_config",
            AsyncMock(return_value=SimpleNamespace(id="gmail", provider="gmail")),
        ),
        patch(f"{module}.capture"),
        patch(f"{module}.handle_oauth_connection", AsyncMock(return_value=connected)) as record,
    ):
        yield record


@pytest.fixture(autouse=True)
def owed() -> Iterator[SimpleNamespace]:
    """Hold the account GAIA has on record, and what a refusal owes Composio."""
    seams = SimpleNamespace(record=AsyncMock(return_value=None), add=AsyncMock())
    module = "app.services.oauth.connect_finish"
    with (
        patch(f"{module}.get_account_record", seams.record),
        patch(f"{module}.outbox_repository.add", seams.add),
    ):
        yield seams


async def _started(path: str = "/integrations", start: ConnectStart | None = None) -> str:
    state = await create_oauth_state(STARTER, path, "gmail", start)
    await attach_connected_account(state, ACCOUNT)
    return state


async def _arrive(client: AsyncClient, state: str, extra: str = "") -> str:
    response = await client.get(
        f"{CALLBACK}?status=success&state={state}{extra}", follow_redirects=False
    )
    return response.headers["location"]


@pytest.fixture
def signed_in(test_app: FastAPI) -> Iterator[dict[str, AuthenticatedUser | None]]:
    """Set who the browser arriving at the callback is signed in as."""
    visitor: dict[str, AuthenticatedUser | None] = {"user": None}
    test_app.dependency_overrides[get_optional_user] = lambda: visitor["user"]
    yield visitor
    test_app.dependency_overrides.pop(get_optional_user, None)


async def test_the_person_who_started_finishes(
    client: AsyncClient,
    recorded: AsyncMock,
    signed_in: dict[str, AuthenticatedUser | None],
) -> None:
    signed_in["user"] = FAKE_USER
    state = await _started(start=ConnectStart(replaces_account_id="acct_expired"))

    with patch("app.api.v1.endpoints.oauth.log.audit") as audited:
        location = await _arrive(client, state)

    assert "oauth_success=true" in location
    recorded.assert_awaited_once()
    assert recorded.await_args is not None
    assert recorded.await_args.kwargs["replaces_account_id"] == "acct_expired"
    audited.assert_called_once_with(
        "integration connected", actor=STARTER, resource="gmail", provider="gmail"
    )


async def test_someone_signed_in_as_another_person_is_refused(
    client: AsyncClient,
    recorded: AsyncMock,
    signed_in: dict[str, AuthenticatedUser | None],
) -> None:
    signed_in["user"] = FAKE_USER.model_copy(update={"user_id": STRANGER})

    location = await _arrive(client, await _started())

    assert "oauth_error=not_started_here" in location
    recorded.assert_not_awaited()


async def test_a_browser_with_no_session_is_refused(
    unauthed_client: AsyncClient,
    recorded: AsyncMock,
    signed_in: dict[str, AuthenticatedUser | None],
) -> None:
    location = await _arrive(unauthed_client, await _started())

    assert location == f"{settings.FRONTEND_URL}/integrations?oauth_error=not_started_here"
    recorded.assert_not_awaited()


async def test_the_callback_cannot_name_another_account(
    client: AsyncClient,
    recorded: AsyncMock,
    signed_in: dict[str, AuthenticatedUser | None],
) -> None:
    signed_in["user"] = FAKE_USER

    await _arrive(client, await _started(), extra="&connectedAccountId=ca_other")

    assert recorded.await_args is not None
    assert recorded.await_args.kwargs["connected_account_id"] == ACCOUNT


async def test_a_refused_sign_in_is_removed_at_composio(
    unauthed_client: AsyncClient,
    recorded: AsyncMock,
    signed_in: dict[str, AuthenticatedUser | None],
    owed: SimpleNamespace,
) -> None:
    await _arrive(unauthed_client, await _started())

    ((sent,), kwargs) = owed.add.await_args
    assert [(o.key, o.payload.connected_account_id) for o in sent] == [(ACCOUNT, ACCOUNT)]
    assert kwargs == {"user_id": STARTER}


async def test_a_refusal_leaves_an_account_gaia_already_holds(
    unauthed_client: AsyncClient,
    recorded: AsyncMock,
    signed_in: dict[str, AuthenticatedUser | None],
    owed: SimpleNamespace,
) -> None:
    held = IntegrationAccount(id="a1", connected_account_id=ACCOUNT, label="ada")
    owed.record.return_value = UserIntegrationDocument(
        user_id=STARTER, integration_id="gmail", accounts=[held]
    )

    location = await _arrive(unauthed_client, await _started())

    assert "oauth_error=not_started_here" in location
    owed.record.assert_awaited_once_with(STARTER, "gmail")
    owed.add.assert_not_awaited()


async def test_the_browser_a_connect_link_was_opened_in_finishes(
    unauthed_client: AsyncClient,
    recorded: AsyncMock,
    signed_in: dict[str, AuthenticatedUser | None],
) -> None:
    state = await _started(start=ConnectStart(entry=ConnectEntry.LINK, browser_nonce="opened"))
    unauthed_client.cookies.set(oauth_browser_cookie("gmail"), "opened")

    assert "oauth_success=true" in await _arrive(unauthed_client, state)


async def test_a_link_opened_while_signed_in_as_someone_else_is_refused(
    unauthed_client: AsyncClient,
    recorded: AsyncMock,
    signed_in: dict[str, AuthenticatedUser | None],
) -> None:
    signed_in["user"] = FAKE_USER.model_copy(update={"user_id": STRANGER})
    state = await _started(start=ConnectStart(entry=ConnectEntry.LINK, browser_nonce="opened"))
    unauthed_client.cookies.set(oauth_browser_cookie("gmail"), "opened")

    assert "oauth_error=not_started_here" in await _arrive(unauthed_client, state)
    recorded.assert_not_awaited()


async def test_another_browsers_link_cookie_is_refused(
    unauthed_client: AsyncClient,
    recorded: AsyncMock,
    signed_in: dict[str, AuthenticatedUser | None],
) -> None:
    state = await _started(start=ConnectStart(entry=ConnectEntry.LINK, browser_nonce="opened"))
    unauthed_client.cookies.set(oauth_browser_cookie("gmail"), "guessed")

    assert "oauth_error=not_started_here" in await _arrive(unauthed_client, state)
    recorded.assert_not_awaited()


async def test_with_the_check_off_everyone_finishes_and_it_is_noted(
    unauthed_client: AsyncClient,
    recorded: AsyncMock,
    signed_in: dict[str, AuthenticatedUser | None],
    owed: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "CONNECT_STARTER_CHECK", False)
    with patch("app.services.oauth.connect_finish.log.warning") as noted:
        state = await _started(start=ConnectStart(entry=ConnectEntry.DESKTOP))
        location = await _arrive(unauthed_client, state)

    assert "oauth_success=true" in location
    owed.add.assert_not_awaited()
    assert noted.call_args.kwargs == {
        "connect_entry": "desktop",
        "integration_id": "gmail",
        "signed_in": False,
        "refused": False,
    }


async def test_with_the_check_off_a_phone_finishes_and_is_not_noted(
    unauthed_client: AsyncClient,
    recorded: AsyncMock,
    signed_in: dict[str, AuthenticatedUser | None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "CONNECT_STARTER_CHECK", False)
    with patch("app.services.oauth.connect_finish.log.warning") as noted:
        location = await _arrive(unauthed_client, await _started(MOBILE_CONNECT_RETURN_PATH))

    assert location.startswith("gaiamobile://integrations/connected?oauth_success=true")
    noted.assert_not_called()


async def test_a_sign_in_that_was_never_authorized_is_not_recorded(
    client: AsyncClient,
    recorded: AsyncMock,
    signed_in: dict[str, AuthenticatedUser | None],
    owed: SimpleNamespace,
) -> None:
    signed_in["user"] = FAKE_USER
    pending = MagicMock(status="INITIATED", user_id=STARTER)
    composio = MagicMock()
    composio.get_connected_account_by_id.return_value = pending
    module = "app.services.oauth.composio_callback"
    with (
        patch(f"{module}.get_composio_service", return_value=composio),
        patch(f"{module}._AUTHORIZED_RETRY_SECONDS", 0),
    ):
        location = await _arrive(client, await _started())

    assert "oauth_error=failed" in location
    recorded.assert_not_awaited()
    owed.add.assert_awaited_once()


async def _code_from_phone(client: AsyncClient) -> str:
    location = await _arrive(client, await _started(MOBILE_CONNECT_RETURN_PATH))
    address, code = location.split("?handback=")
    assert address == "gaiamobile://integrations/connected"
    return code


async def test_the_phone_app_finishes_what_it_started_once(
    test_app: FastAPI,
    client: AsyncClient,
    unauthed_client: AsyncClient,
    recorded: AsyncMock,
    signed_in: dict[str, AuthenticatedUser | None],
) -> None:
    code = await _code_from_phone(unauthed_client)
    test_app.dependency_overrides[get_current_user] = (
        lambda: FAKE_USER
    )  # unauthed_client restores it
    recorded.assert_not_awaited()

    first = await client.post(HANDBACK, json={"code": code})
    again = await client.post(HANDBACK, json={"code": code})

    assert recorded.await_args is not None
    assert isinstance(recorded.await_args.kwargs["background_tasks"], BackgroundTasks)
    assert (first.status_code, first.json()) == (200, {"integrationId": "gmail"})
    assert again.status_code == 400
    recorded.assert_awaited_once()


@pytest.mark.usefixtures("signed_in")
async def test_another_persons_phone_cannot_finish_it(
    test_app: FastAPI,
    client: AsyncClient,
    unauthed_client: AsyncClient,
    recorded: AsyncMock,
    owed: SimpleNamespace,
) -> None:
    code = await _code_from_phone(unauthed_client)
    stranger = FAKE_USER.model_copy(update={"user_id": STRANGER})
    test_app.dependency_overrides[get_current_user] = (
        lambda: stranger
    )  # unauthed_client restores it

    with patch("app.services.oauth.connect_finish.log.warning") as noted:
        response = await client.post(HANDBACK, json={"code": code})

    assert response.status_code == 400
    recorded.assert_not_awaited()
    owed.add.assert_awaited_once()
    assert noted.call_args_list[0].kwargs == {
        "connect_entry": "phone",
        "integration_id": "gmail",
        "signed_in": True,
        "refused": True,
    }
