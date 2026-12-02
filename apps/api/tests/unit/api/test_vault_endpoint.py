"""The vault REST routes: status codes, the service calls each makes, and the events each emits."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from httpx import AsyncClient
import pytest

from app.constants.vault import SecretRequestKind, SecretRequestOutcome, VaultItemKind
from app.schemas.vault import (
    CreateVaultItemRequest,
    SecretRequestPreview,
    SecretRequestSaved,
    SubmitSecretRequest,
    UpdateVaultItemRequest,
    VaultItemResponse,
)
from app.services.vault.items import VaultItemInvalidError, VaultItemNotFoundError
from app.services.vault.kinds import kind_specs
from app.services.vault.request_links import SecretRequestNotFoundError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.vault import VaultGrantRevoked, VaultItemDeleted
from tests.helpers import captured_wide_event

BASE = "/api/v1/vault"
USER_ID = "507f1f77bcf86cd799439011"
MODULE = "app.api.v1.endpoints.vault"
NOW = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
REQUEST_GONE = "This request has expired or was already used"


def _item(name: str = "Github") -> VaultItemResponse:
    return VaultItemResponse(
        id="item-1",
        name=name,
        kind=VaultItemKind.API_KEY,
        hosts=["github.com"],
        has_username=False,
        has_totp=False,
        include_subdomains=False,
        created_at=NOW,
        secret_updated_at=NOW,
    )


def _preview() -> SecretRequestPreview:
    return SecretRequestPreview(
        request_id="req-1",
        kind=SecretRequestKind.VAULT_ITEM,
        title="Save Github",
        purpose="Typed on github.com",
        fields=[],
        expires_at=NOW,
    )


@pytest.fixture
async def event() -> AsyncIterator[dict[str, Any]]:
    """Yield the wide event the request writes, live until the response is back."""
    async with captured_wide_event() as fields:
        yield fields


@pytest.fixture
def capture_event():
    with patch(f"{MODULE}.capture") as captured:
        yield captured


@pytest.fixture
def capture_saved():
    with patch(f"{MODULE}.capture_item_saved") as captured:
        yield captured


class TestListItems:
    @patch(f"{MODULE}.list_items", new_callable=AsyncMock)
    async def test_lists_the_callers_items_with_the_kinds_forms(
        self, mock_list: AsyncMock, client: AsyncClient, event: dict[str, Any]
    ) -> None:
        mock_list.return_value = [_item()]

        resp = await client.get(f"{BASE}/items")

        assert resp.status_code == 200
        body = resp.json()
        assert [i["id"] for i in body["items"]] == ["item-1"]
        assert [k["kind"] for k in body["kinds"]] == [s.kind.value for s in kind_specs()]
        mock_list.assert_awaited_once_with(USER_ID)
        assert event["user"] == {"id": USER_ID}
        assert event["vault"] == {"operation": "list", "count": 1}


class TestCreateItem:
    @patch(f"{MODULE}.create_item", new_callable=AsyncMock)
    async def test_a_saved_item_answers_201_and_counts_one_settings_save(
        self,
        mock_create: AsyncMock,
        client: AsyncClient,
        capture_saved: MagicMock,
        event: dict[str, Any],
    ) -> None:
        item = _item()
        mock_create.return_value = item

        resp = await client.post(
            f"{BASE}/items",
            json={"name": "Github", "kind": "api_key", "secret": "ghp_x", "hosts": ["github.com"]},
        )

        assert resp.status_code == 201
        assert resp.json()["id"] == "item-1"
        sent = mock_create.await_args.args
        assert sent[0] == USER_ID
        assert isinstance(sent[1], CreateVaultItemRequest)
        assert sent[1].name == "Github"
        capture_saved.assert_called_once_with(USER_ID, item, via="settings", replaced=False)
        assert event["user"] == {"id": USER_ID}
        assert event["vault"] == {"operation": "create", "kind": "api_key", "item_id": "item-1"}

    @patch(f"{MODULE}.create_item", new_callable=AsyncMock)
    async def test_an_invalid_item_is_a_400_with_the_reason_and_no_event(
        self, mock_create: AsyncMock, client: AsyncClient, capture_saved: MagicMock
    ) -> None:
        mock_create.side_effect = VaultItemInvalidError("You already have an item named Github")

        resp = await client.post(
            f"{BASE}/items", json={"name": "Github", "kind": "api_key", "secret": "ghp_x"}
        )

        assert resp.status_code == 400
        assert resp.json()["message"] == "You already have an item named Github"
        capture_saved.assert_not_called()


class TestUpdateItem:
    @patch(f"{MODULE}.update_item", new_callable=AsyncMock)
    async def test_replacing_the_secret_counts_a_replaced_save(
        self,
        mock_update: AsyncMock,
        client: AsyncClient,
        capture_saved: MagicMock,
        event: dict[str, Any],
    ) -> None:
        item = _item("Renamed")
        mock_update.return_value = item

        resp = await client.patch(f"{BASE}/items/item-1", json={"secret": "new-secret"})

        assert resp.status_code == 200
        assert resp.json()["name"] == "Renamed"
        user_id, item_id, payload = mock_update.await_args.args
        assert (user_id, item_id) == (USER_ID, "item-1")
        assert isinstance(payload, UpdateVaultItemRequest)
        capture_saved.assert_called_once_with(USER_ID, item, via="settings", replaced=True)
        assert event["user"] == {"id": USER_ID}
        assert event["vault"] == {"operation": "update", "item_id": "item-1", "replaced": True}

    @patch(f"{MODULE}.update_item", new_callable=AsyncMock)
    async def test_a_rename_alone_counts_no_save(
        self, mock_update: AsyncMock, client: AsyncClient, capture_saved: MagicMock
    ) -> None:
        mock_update.return_value = _item("Renamed")

        resp = await client.patch(f"{BASE}/items/item-1", json={"name": "Renamed"})

        assert resp.status_code == 200
        capture_saved.assert_not_called()

    @patch(f"{MODULE}.update_item", new_callable=AsyncMock)
    async def test_an_item_that_is_not_the_callers_is_a_404(
        self, mock_update: AsyncMock, client: AsyncClient, capture_saved: MagicMock
    ) -> None:
        mock_update.side_effect = VaultItemNotFoundError("item-1")

        resp = await client.patch(f"{BASE}/items/item-1", json={"name": "x"})

        assert resp.status_code == 404
        assert resp.json()["message"] == "No such vault item"
        capture_saved.assert_not_called()

    @patch(f"{MODULE}.update_item", new_callable=AsyncMock)
    async def test_an_invalid_change_is_a_400_with_the_reason(
        self, mock_update: AsyncMock, client: AsyncClient, capture_saved: MagicMock
    ) -> None:
        mock_update.side_effect = VaultItemInvalidError("A login needs a username")

        resp = await client.patch(f"{BASE}/items/item-1", json={"name": "x"})

        assert resp.status_code == 400
        assert resp.json()["message"] == "A login needs a username"
        capture_saved.assert_not_called()


class TestDeleteItem:
    @patch(f"{MODULE}.delete_item", new_callable=AsyncMock)
    async def test_a_deleted_item_answers_204_and_counts_its_kind(
        self,
        mock_delete: AsyncMock,
        client: AsyncClient,
        capture_event: MagicMock,
        event: dict[str, Any],
    ) -> None:
        mock_delete.return_value = VaultItemKind.LOGIN

        resp = await client.delete(f"{BASE}/items/item-1")

        assert resp.status_code == 204
        assert resp.content == b""
        mock_delete.assert_awaited_once_with(USER_ID, "item-1")
        capture_event.assert_called_once_with(UserId(USER_ID), VaultItemDeleted(kind="login"))
        assert event["user"] == {"id": USER_ID}
        assert event["vault"] == {"operation": "delete", "item_id": "item-1", "kind": "login"}

    @patch(f"{MODULE}.delete_item", new_callable=AsyncMock)
    async def test_an_item_that_is_not_the_callers_is_a_404_and_counts_nothing(
        self, mock_delete: AsyncMock, client: AsyncClient, capture_event: MagicMock
    ) -> None:
        mock_delete.side_effect = VaultItemNotFoundError("item-1")

        resp = await client.delete(f"{BASE}/items/item-1")

        assert resp.status_code == 404
        assert resp.json()["message"] == "No such vault item"
        capture_event.assert_not_called()


class TestRevokeGrant:
    @patch(f"{MODULE}.revoke_grant", new_callable=AsyncMock)
    async def test_a_revoked_grant_answers_204_and_counts_its_kind(
        self,
        mock_revoke: AsyncMock,
        client: AsyncClient,
        capture_event: MagicMock,
        event: dict[str, Any],
    ) -> None:
        mock_revoke.return_value = VaultItemKind.API_KEY

        resp = await client.delete(f"{BASE}/grants/7")

        assert resp.status_code == 204
        mock_revoke.assert_awaited_once_with(USER_ID, 7)
        capture_event.assert_called_once_with(UserId(USER_ID), VaultGrantRevoked(kind="api_key"))
        assert event["user"] == {"id": USER_ID}
        assert event["vault"] == {"operation": "revoke", "grant_id": 7, "kind": "api_key"}

    @patch(f"{MODULE}.revoke_grant", new_callable=AsyncMock)
    async def test_a_grant_that_is_not_the_callers_is_a_404_and_counts_nothing(
        self, mock_revoke: AsyncMock, client: AsyncClient, capture_event: MagicMock
    ) -> None:
        mock_revoke.return_value = None

        resp = await client.delete(f"{BASE}/grants/7")

        assert resp.status_code == 404
        assert resp.json()["message"] == "No such grant"
        capture_event.assert_not_called()


class TestSecretRequestPreview:
    @patch(f"{MODULE}.preview", new_callable=AsyncMock)
    @patch(f"{MODULE}.owned_request", new_callable=AsyncMock)
    async def test_the_owner_sees_the_requests_preview(
        self,
        mock_owned: AsyncMock,
        mock_preview: AsyncMock,
        client: AsyncClient,
        event: dict[str, Any],
    ) -> None:
        mock_owned.return_value = MagicMock()
        mock_preview.return_value = _preview()

        resp = await client.get(f"{BASE}/requests/req-1")

        assert resp.status_code == 200
        assert resp.json()["request_id"] == "req-1"
        mock_owned.assert_awaited_once_with(USER_ID, "req-1")
        mock_preview.assert_awaited_once_with(mock_owned.return_value)
        assert event["user"] == {"id": USER_ID}
        assert event["vault"] == {"operation": "request_preview", "request_kind": "vault_item"}

    @patch(f"{MODULE}.owned_request", new_callable=AsyncMock)
    async def test_another_users_or_a_spent_request_is_a_404(
        self, mock_owned: AsyncMock, client: AsyncClient
    ) -> None:
        mock_owned.side_effect = SecretRequestNotFoundError("req-1")

        resp = await client.get(f"{BASE}/requests/req-1")

        assert resp.status_code == 404
        assert resp.json()["message"] == REQUEST_GONE


class TestOpenSecretLink:
    @patch(f"{MODULE}.preview", new_callable=AsyncMock)
    @patch(f"{MODULE}.open_link", new_callable=AsyncMock)
    async def test_opening_a_link_spends_it_and_shows_the_request(
        self,
        mock_open: AsyncMock,
        mock_preview: AsyncMock,
        client: AsyncClient,
        event: dict[str, Any],
    ) -> None:
        mock_open.return_value = MagicMock()
        mock_preview.return_value = _preview()

        resp = await client.get(f"{BASE}/links/abc123")

        assert resp.status_code == 200
        assert resp.json()["title"] == "Save Github"
        mock_open.assert_awaited_once_with(USER_ID, "abc123")
        mock_preview.assert_awaited_once_with(mock_open.return_value)
        assert event["user"] == {"id": USER_ID}
        assert event["vault"] == {"operation": "link_open", "request_kind": "vault_item"}

    @patch(f"{MODULE}.open_link", new_callable=AsyncMock)
    async def test_a_link_that_is_not_the_callers_or_is_spent_is_a_404(
        self, mock_open: AsyncMock, client: AsyncClient
    ) -> None:
        mock_open.side_effect = SecretRequestNotFoundError("abc123")

        resp = await client.get(f"{BASE}/links/abc123")

        assert resp.status_code == 404
        assert resp.json()["message"] == REQUEST_GONE


class TestSubmitSecretRequest:
    @patch(f"{MODULE}.submit", new_callable=AsyncMock)
    @patch(f"{MODULE}.owned_request", new_callable=AsyncMock)
    async def test_the_values_and_the_host_confirmation_reach_the_save(
        self,
        mock_owned: AsyncMock,
        mock_submit: AsyncMock,
        client: AsyncClient,
        event: dict[str, Any],
    ) -> None:
        pending = MagicMock()
        pending.target.kind = SecretRequestKind.VAULT_ITEM
        mock_owned.return_value = pending
        mock_submit.return_value = SecretRequestSaved(
            status=SecretRequestOutcome.SAVED, item_id="item-1"
        )

        resp = await client.post(
            f"{BASE}/requests/req-1", json={"values": {"secret": "ghp_x"}, "add_hosts": True}
        )

        assert resp.status_code == 200
        assert resp.json() == {"status": "saved", "error": None, "item_id": "item-1"}
        mock_owned.assert_awaited_once_with(USER_ID, "req-1")
        saved_to, values = mock_submit.await_args.args
        assert saved_to is pending
        assert values["secret"].get_secret_value() == "ghp_x"
        assert mock_submit.await_args.kwargs == {"add_hosts": True}
        assert event["user"] == {"id": USER_ID}
        assert event["vault"] == {
            "operation": "request_submit",
            "request_kind": "vault_item",
            "outcome": "saved",
        }

    @patch(f"{MODULE}.submit", new_callable=AsyncMock)
    @patch(f"{MODULE}.owned_request", new_callable=AsyncMock)
    async def test_a_request_that_is_not_the_callers_is_a_404_and_saves_nothing(
        self, mock_owned: AsyncMock, mock_submit: AsyncMock, client: AsyncClient
    ) -> None:
        mock_owned.side_effect = SecretRequestNotFoundError("req-1")

        resp = await client.post(f"{BASE}/requests/req-1", json={"values": {"secret": "x"}})

        assert resp.status_code == 404
        assert resp.json()["message"] == REQUEST_GONE
        mock_submit.assert_not_called()

    async def test_the_submit_body_refuses_fields_it_does_not_name(
        self, client: AsyncClient
    ) -> None:
        resp = await client.post(f"{BASE}/requests/req-1", json={"values": {}, "role": "admin"})

        assert resp.status_code == 422
        assert SubmitSecretRequest.model_config["extra"] == "forbid"
