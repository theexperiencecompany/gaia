"""A secret request shows the fields its target needs and saves them through the target's own path; a refusal keeps it for a retry."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import SecretStr
import pytest

from app.constants.vault import SecretRequestKind, SecretRequestOutcome, VaultItemKind
from app.constants.waits import WaitCondition
from app.models.connector_auth import CredentialField, FieldInput
from app.models.secret_request_models import SecretRequest
from app.models.vault_db_models import VaultItem
from app.schemas.vault import (
    ConnectorKeyTarget,
    McpTokenTarget,
    SecretRequestTarget,
    UpdateVaultItemRequest,
    VaultItemResponse,
    VaultItemTarget,
)
from app.services.connectors.service import ConnectorNotFoundError
from app.services.vault.items import VaultItemInvalidError, VaultItemNotFoundError
from app.services.vault.request_links import SecretRequestNotFoundError
from app.services.vault.requests import preview, submit
from shared.py.analytics import UserId
from shared.py.analytics.catalog.vault import VaultItemSaved

MODULE = "app.services.vault.requests"
USER = "507f1f77bcf86cd799439011"
NOW = datetime(2026, 12, 1, tzinfo=UTC)
LOGIN = VaultItemTarget(item_kind=VaultItemKind.LOGIN, name="GitHub", hosts=["github.com"])


def _request(
    target: SecretRequestTarget,
    by_link: bool = False,
    conversation_id: str | None = None,
) -> SecretRequest:
    return SecretRequest(
        id="req-1",
        user_id=USER,
        target=target,
        reason="to sign in",
        conversation_id=conversation_id,
        by_link=by_link,
        expires_at=NOW,
    )


@pytest.fixture(autouse=True)
def _no_saved_item() -> Iterator[None]:
    """No item to replace unless a case puts one in: preview reads it to name the hosts it would add."""
    with patch(f"{MODULE}.find_item", AsyncMock(return_value=None)):
        yield


def _fields(shown: Any) -> list[tuple[str, str, FieldInput, str | None]]:
    return [(f.name, f.label, f.input, f.placeholder) for f in shown.fields]


async def test_a_login_asks_for_a_username_and_a_password_and_names_its_site() -> None:
    shown = await preview(_request(LOGIN))

    assert (shown.request_id, shown.kind, shown.title) == (
        "req-1",
        SecretRequestKind.VAULT_ITEM,
        "Add GitHub to your vault",
    )
    assert (shown.purpose, shown.site, shown.icon_url, shown.expires_at) == (
        "to sign in",
        "github.com",
        None,
        NOW,
    )
    assert _fields(shown) == [
        ("username", "Username or email", FieldInput.TEXT, "you@example.com"),
        ("secret", "Password", FieldInput.SECRET, None),
    ]


async def test_a_login_with_a_2fa_key_also_asks_for_the_setup_key() -> None:
    shown = await preview(_request(LOGIN.model_copy(update={"with_totp": True})))

    assert _fields(shown)[-1] == (
        "totp_seed",
        "2FA setup key (optional)",
        FieldInput.SECRET,
        "JBSW Y3DP EHPK 3PXP",
    )
    assert len(shown.fields) == 3


@pytest.mark.parametrize(
    ("kind", "label", "input_kind"),
    [
        (VaultItemKind.API_KEY, "API key", FieldInput.SECRET),
        (VaultItemKind.NOTE, "Note", FieldInput.FILE),
    ],
)
async def test_a_key_or_note_asks_only_for_its_one_value_and_has_no_site(
    kind: VaultItemKind, label: str, input_kind: FieldInput
) -> None:
    shown = await preview(_request(VaultItemTarget(item_kind=kind, name="Thing")))

    assert _fields(shown) == [("secret", label, input_kind, None)]
    assert shown.site is None


async def test_a_connector_key_shows_the_connectors_own_fields_and_provider() -> None:
    key_fields = [CredentialField(name="token", label="Access token")]
    doc = SimpleNamespace(name="Linear", icon_url="https://icon.test/l.png")
    spec = SimpleNamespace(provider_domain="linear.app", key=SimpleNamespace(fields=key_fields))

    with patch(f"{MODULE}.load_connector", AsyncMock(return_value=(doc, spec))) as loaded:
        shown = await preview(_request(ConnectorKeyTarget(integration_id="linear")))

    loaded.assert_awaited_once_with(USER, "linear")
    assert (shown.kind, shown.title, shown.site, shown.icon_url) == (
        SecretRequestKind.CONNECTOR_KEY,
        "Connect Linear",
        "linear.app",
        "https://icon.test/l.png",
    )
    assert shown.fields == key_fields
    assert shown.purpose == "to sign in"


async def test_a_connector_with_no_key_method_has_nothing_to_ask_for() -> None:
    spec = SimpleNamespace(provider_domain="linear.app", key=None)

    with patch(f"{MODULE}.load_connector", AsyncMock(return_value=(SimpleNamespace(), spec))):
        with pytest.raises(SecretRequestNotFoundError, match="^linear$"):
            await preview(_request(ConnectorKeyTarget(integration_id="linear")))


async def test_an_mcp_server_asks_for_its_token_and_shows_no_site() -> None:
    resolved = SimpleNamespace(name="Notion", icon_url="https://icon.test/n.png")

    with patch(
        f"{MODULE}.IntegrationResolver.resolve_for_user", AsyncMock(return_value=resolved)
    ) as resolve:
        shown = await preview(_request(McpTokenTarget(integration_id="notion")))

    resolve.assert_awaited_once_with("notion", USER)
    assert (shown.kind, shown.title, shown.site, shown.icon_url) == (
        SecretRequestKind.MCP_TOKEN,
        "Connect Notion",
        None,
        "https://icon.test/n.png",
    )
    assert _fields(shown) == [("token", "API token", FieldInput.SECRET, None)]


async def test_an_mcp_server_that_is_gone_has_no_page() -> None:
    with patch(f"{MODULE}.IntegrationResolver.resolve_for_user", AsyncMock(return_value=None)):
        with pytest.raises(SecretRequestNotFoundError, match="^notion$"):
            await preview(_request(McpTokenTarget(integration_id="notion")))


@dataclass
class _Fakes:
    find: AsyncMock
    create: AsyncMock
    update: AsyncMock
    wait_met: AsyncMock
    notice: AsyncMock
    delete: AsyncMock
    captured: MagicMock


def _saved_item() -> VaultItemResponse:
    return VaultItemResponse(
        id="item-9",
        name="GitHub",
        kind=VaultItemKind.LOGIN,
        hosts=["github.com"],
        has_username=True,
        has_totp=False,
        include_subdomains=False,
        created_at=NOW,
        secret_updated_at=NOW,
    )


@contextmanager
def _paths(existing: VaultItem | None = None) -> Iterator[_Fakes]:
    fakes = _Fakes(
        find=AsyncMock(return_value=existing),
        create=AsyncMock(return_value=_saved_item()),
        update=AsyncMock(return_value=_saved_item()),
        wait_met=AsyncMock(),
        notice=AsyncMock(),
        delete=AsyncMock(),
        captured=MagicMock(),
    )
    with (
        patch(f"{MODULE}.find_item", fakes.find),
        patch(f"{MODULE}.create_item", fakes.create),
        patch(f"{MODULE}.update_item", fakes.update),
        patch(f"{MODULE}.report_wait_met", fakes.wait_met),
        patch(f"{MODULE}.log_notice", fakes.notice),
        patch(f"{MODULE}.secret_request_repository.delete", fakes.delete),
        patch("app.services.vault.items.capture", fakes.captured),
    ):
        yield fakes


def _values(**plain: str) -> dict[str, SecretStr]:
    return {name: SecretStr(value) for name, value in plain.items()}


async def test_a_new_login_is_created_from_what_was_entered_and_the_request_is_spent() -> None:
    request = _request(LOGIN.model_copy(update={"with_totp": True}))

    with _paths() as fakes:
        saved = await submit(
            request, _values(username="octocat", secret="pw", totp_seed="JBSW"), add_hosts=False
        )

    assert (saved.status, saved.item_id, saved.error) == (
        SecretRequestOutcome.SAVED,
        "item-9",
        None,
    )
    fakes.find.assert_awaited_once_with(USER, "GitHub")
    [call] = fakes.create.await_args_list
    created = call.args[1]
    assert call.args[0] == USER
    assert (created.name, created.kind, created.hosts, created.username) == (
        "GitHub",
        VaultItemKind.LOGIN,
        ["github.com"],
        "octocat",
    )
    assert created.secret.get_secret_value() == "pw"
    assert created.totp_seed.get_secret_value() == "JBSW"
    fakes.update.assert_not_awaited()
    fakes.delete.assert_awaited_once_with("req-1")
    fakes.wait_met.assert_awaited_once_with(USER, WaitCondition.SECRET_SAVED, "req-1")
    fakes.captured.assert_called_once_with(
        UserId(USER), VaultItemSaved(kind="login", via="secret_request", replaced=False)
    )


async def test_a_login_with_no_2fa_key_entered_creates_none() -> None:
    with _paths() as fakes:
        await submit(_request(LOGIN), _values(secret="pw"), add_hosts=False)

    assert fakes.create.await_args.args[1].totp_seed is None
    assert fakes.create.await_args.args[1].username is None


def _github(hosts: list[str]) -> VaultItem:
    return VaultItem(
        id="item-1", user_id=USER, name="GitHub", kind=VaultItemKind.LOGIN, hosts=hosts
    )


async def test_replacing_an_items_value_never_moves_where_it_is_used() -> None:
    target = LOGIN.model_copy(update={"hosts": ["z.com", "a.com"]})

    with _paths(_github(["a.com"])) as fakes:
        saved = await submit(
            _request(target), _values(username="me", secret="pw", totp_seed="JBSW"), add_hosts=False
        )

    assert saved.status is SecretRequestOutcome.SAVED
    fakes.create.assert_not_awaited()
    [call] = fakes.update.await_args_list
    assert call.args[:2] == (USER, "item-1")
    changed = call.args[2]
    assert isinstance(changed, UpdateVaultItemRequest)
    assert (changed.username, changed.hosts) == ("me", None)
    assert changed.secret is not None
    assert changed.secret.get_secret_value() == "pw"
    assert changed.totp_seed is not None
    assert changed.totp_seed.get_secret_value() == "JBSW"
    fakes.captured.assert_called_once_with(
        UserId(USER), VaultItemSaved(kind="login", via="secret_request", replaced=True)
    )


async def test_the_page_shows_every_host_a_replace_would_add_and_adds_them_only_when_confirmed() -> (
    None
):
    target = LOGIN.model_copy(update={"hosts": ["z.com", "a.com", "b.com"]})

    with _paths(_github(["a.com"])) as fakes:
        shown = await preview(_request(target))
        await submit(_request(target), _values(secret="pw"), add_hosts=True)

    assert shown.title == "Replace GitHub in your vault"
    assert shown.new_hosts == ["b.com", "z.com"]
    assert fakes.update.await_args.args[2].hosts == ["a.com", "b.com", "z.com"]


async def test_a_new_item_has_no_hosts_to_confirm() -> None:
    shown = await preview(_request(LOGIN))

    assert shown.new_hosts == []


async def test_an_item_to_replace_is_looked_up_by_its_id_before_its_name() -> None:
    target = LOGIN.model_copy(update={"replaces_item_id": "item-7"})

    with _paths() as fakes:
        await submit(_request(target), _values(secret="pw"), add_hosts=False)

    fakes.find.assert_awaited_once_with(USER, "item-7")


async def test_an_item_of_another_kind_is_created_not_overwritten() -> None:
    existing = VaultItem(
        id="item-1", user_id=USER, name="GitHub", kind=VaultItemKind.NOTE, hosts=[]
    )

    with _paths(existing) as fakes:
        await submit(_request(LOGIN), _values(secret="pw"), add_hosts=False)

    fakes.update.assert_not_awaited()
    fakes.create.assert_awaited_once()
    assert fakes.captured.call_args.args[1].replaced is False


@pytest.mark.parametrize(
    ("kind", "says"),
    [
        (VaultItemKind.LOGIN, "Enter the password."),
        (VaultItemKind.API_KEY, "Enter the api key."),
        (VaultItemKind.NOTE, "Enter the note."),
    ],
)
@pytest.mark.parametrize("entered", [{}, {"secret": "   "}, {"secret": ""}])
async def test_a_request_with_no_value_is_refused_and_nothing_is_saved(
    kind: VaultItemKind, says: str, entered: dict[str, str]
) -> None:
    hosts = ["github.com"] if kind is VaultItemKind.LOGIN else []
    target = VaultItemTarget(item_kind=kind, name="Thing", hosts=hosts)

    with _paths() as fakes:
        saved = await submit(_request(target), _values(**entered), add_hosts=False)

    assert (saved.status, saved.error) == (SecretRequestOutcome.ERROR, says)
    fakes.find.assert_not_awaited()
    fakes.create.assert_not_awaited()
    fakes.delete.assert_not_awaited()
    fakes.wait_met.assert_not_awaited()
    fakes.captured.assert_not_called()


@pytest.mark.parametrize(
    "failure", [VaultItemInvalidError("Bad item."), VaultItemNotFoundError("x")]
)
async def test_a_vault_refusal_is_the_users_copy_and_keeps_the_request(failure: Exception) -> None:
    with _paths() as fakes:
        fakes.create.side_effect = failure
        saved = await submit(_request(LOGIN), _values(secret="pw"), add_hosts=False)

    assert (saved.status, saved.error, saved.item_id) == (
        SecretRequestOutcome.ERROR,
        str(failure),
        None,
    )
    fakes.delete.assert_not_awaited()
    fakes.wait_met.assert_not_awaited()
    fakes.captured.assert_not_called()


async def test_a_refusal_on_a_link_tells_the_chat_to_try_the_same_link_again() -> None:
    request = _request(LOGIN, by_link=True, conversation_id="conv-1")

    with _paths() as fakes:
        fakes.create.side_effect = VaultItemInvalidError("Bad item.")
        await submit(request, _values(secret="pw"), add_hosts=False)

    [call] = fakes.notice.await_args_list
    conversation_id, user_id, notice_id, text = call.args
    assert (conversation_id, user_id) == ("conv-1", USER)
    assert notice_id.startswith("secret-request-refused:req-1:")
    assert text == "That didn't work: Bad item. Try again on the same link."


@pytest.mark.parametrize(
    ("by_link", "conversation_id"),
    [(False, "conv-1"), (True, None)],
    ids=["a card in the app", "a link with no chat"],
)
async def test_a_refusal_with_no_chat_to_tell_says_nothing_to_one(
    by_link: bool, conversation_id: str | None
) -> None:
    request = _request(LOGIN, by_link=by_link, conversation_id=conversation_id)

    with _paths() as fakes:
        fakes.create.side_effect = VaultItemInvalidError("Bad item.")
        await submit(request, _values(secret="pw"), add_hosts=False)

    fakes.notice.assert_not_awaited()


async def test_a_save_on_a_link_does_not_notice_the_chat() -> None:
    with _paths() as fakes:
        await submit(
            _request(LOGIN, by_link=True, conversation_id="conv-1"),
            _values(secret="pw"),
            add_hosts=False,
        )

    fakes.notice.assert_not_awaited()


@contextmanager
def _connector(
    resolved: object | None, result: object | Exception
) -> Iterator[tuple[AsyncMock, AsyncMock]]:
    initiate = (
        AsyncMock(side_effect=result)
        if isinstance(result, Exception)
        else AsyncMock(return_value=result)
    )
    with (
        patch(f"{MODULE}.IntegrationResolver.resolve_for_user", AsyncMock(return_value=resolved)),
        patch(f"{MODULE}.initiate_integration_connection", initiate),
        patch(f"{MODULE}.secret_request_repository.delete", AsyncMock()) as delete,
    ):
        yield initiate, delete


async def test_a_connector_key_is_connected_with_every_field_entered() -> None:
    resolved = SimpleNamespace(name="Linear")
    target = ConnectorKeyTarget(integration_id="linear")

    with _connector(resolved, SimpleNamespace(status="connected", error=None)) as (
        initiate,
        delete,
    ):
        saved = await submit(_request(target), _values(token="t", region="eu"), add_hosts=False)

    assert (saved.status, saved.error) == (SecretRequestOutcome.SAVED, None)
    initiate.assert_awaited_once_with(
        USER, resolved, bearer_token=None, connector_fields={"token": "t", "region": "eu"}
    )
    delete.assert_awaited_once_with("req-1")


async def test_an_mcp_token_is_connected_as_the_servers_bearer_token() -> None:
    resolved = SimpleNamespace(name="Notion")
    target = McpTokenTarget(integration_id="notion")

    with _connector(resolved, SimpleNamespace(status="connected", error=None)) as (initiate, _):
        await submit(_request(target), _values(token="secret-token"), add_hosts=False)

    initiate.assert_awaited_once_with(
        USER, resolved, bearer_token="secret-token", connector_fields=None
    )


@pytest.mark.parametrize(
    ("resolved", "result"),
    [
        (None, SimpleNamespace(status="connected")),
        (SimpleNamespace(), ConnectorNotFoundError("gone")),
    ],
    ids=["integration gone", "connector gone"],
)
async def test_an_integration_that_is_no_longer_available_says_so(
    resolved: object | None, result: object
) -> None:
    with _connector(resolved, result) as (_, delete):
        saved = await submit(
            _request(McpTokenTarget(integration_id="notion")), _values(token="t"), add_hosts=False
        )

    assert (saved.status, saved.error) == (
        SecretRequestOutcome.ERROR,
        "This integration is no longer available.",
    )
    delete.assert_not_awaited()


@pytest.mark.parametrize(
    ("provider_error", "shown"),
    [("Key rejected.", "Key rejected."), (None, "That didn't connect.")],
)
async def test_a_connection_the_provider_refuses_says_why_or_says_it_did_not_connect(
    provider_error: str | None, shown: str
) -> None:
    refused = SimpleNamespace(status="error", error=provider_error)

    with _connector(SimpleNamespace(), refused) as (_, delete):
        saved = await submit(
            _request(ConnectorKeyTarget(integration_id="linear")),
            _values(token="bad"),
            add_hosts=False,
        )

    assert (saved.status, saved.error) == (SecretRequestOutcome.ERROR, shown)
    delete.assert_not_awaited()


async def test_the_integration_is_resolved_for_the_user_who_was_asked() -> None:
    with (
        patch(
            f"{MODULE}.IntegrationResolver.resolve_for_user", AsyncMock(return_value=None)
        ) as resolve,
        patch(f"{MODULE}.secret_request_repository.delete", AsyncMock()),
    ):
        await submit(
            _request(ConnectorKeyTarget(integration_id="linear")),
            _values(token="t"),
            add_hosts=False,
        )

    resolve.assert_awaited_once_with("linear", USER)
