"""A credential is sealed for the user it belongs to: no other user's cell opens it."""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from unittest.mock import patch

from cryptography.fernet import Fernet
import pytest

from app.models.connector_credentials import (
    KeyCredential,
)
from app.models.db_oauth import MCPAuthType, MCPCredential, MCPCredentialStatus
from app.models.mcp_config import DCRClientRegistration
from app.services.envelope.cipher import (
    CredentialCell,
    CredentialColumn,
    CredentialPurpose,
    CredentialUnreadableError,
    UnreadableReason,
    VaultCell,
    VaultField,
)
from app.services.envelope.sealing import audited_open
from app.services.mcp.connector_credential_store import ConnectorCredentialStore
from app.services.mcp.credential_vault import CredentialVault
from app.services.mcp.dcr_registration import DCRRegistrationStore
from tests.credential_helpers import opened
from tests.helpers import TEST_CREDENTIAL_KEY

USER = "507f1f77bcf86cd799439011"
OTHER_USER = "507f1f77bcf86cd799439012"
INTEGRATION = "c0ffee00-0000-4000-8000-000000000007"
Rows = dict[tuple[str, str], MCPCredential]


class _Result:
    def __init__(self, row: MCPCredential | None) -> None:
        self._row = row

    def scalar_one_or_none(self) -> MCPCredential | None:
        return self._row


class _Session:
    def __init__(self, rows: Rows) -> None:
        self._rows = rows

    async def execute(self, key: tuple[str, str]) -> _Result:
        return _Result(self._rows.get(key))

    def add(self, row: MCPCredential) -> None:
        self._rows[(row.user_id, row.integration_id)] = row

    async def commit(self) -> None:
        return None


@contextmanager
def _rows_in_memory() -> Iterator[Rows]:
    rows: Rows = {}

    @asynccontextmanager
    async def session() -> AsyncIterator[_Session]:
        yield _Session(rows)

    def row_key(user_id: str, integration_id: str) -> tuple[str, str]:
        return (user_id, integration_id)

    with (
        patch("app.services.mcp.connector_credential_store.get_db_session", session),
        patch("app.services.mcp.connector_credential_store.credential_row", row_key),
        patch("app.services.mcp.dcr_registration.get_db_session", session),
        patch("app.services.mcp.dcr_registration.credential_row", row_key),
    ):
        yield rows


def _opens_for(user_id: str, column: CredentialColumn, sealed: str) -> str:
    cell = CredentialCell(user_id=user_id, integration_id=INTEGRATION, column=column)
    return opened(cell, sealed)


async def test_a_connector_credential_is_sealed_for_the_user_who_stored_it(
    credential_key: None,
) -> None:
    with _rows_in_memory() as rows:
        await ConnectorCredentialStore(USER).store(
            INTEGRATION, KeyCredential(values={"token": "ghp_secret"})
        )

    sealed = rows[(USER, INTEGRATION)].credential
    assert sealed is not None
    assert "ghp_secret" in _opens_for(USER, CredentialColumn.CREDENTIAL, sealed)
    with pytest.raises(CredentialUnreadableError):
        _opens_for(OTHER_USER, CredentialColumn.CREDENTIAL, sealed)


async def test_a_stored_connector_credential_reads_back_for_its_user(
    credential_key: None,
) -> None:
    credential = KeyCredential(values={"token": "ghp_secret"})
    with _rows_in_memory():
        await ConnectorCredentialStore(USER).store(INTEGRATION, credential)

        assert await ConnectorCredentialStore(USER).get(INTEGRATION, CredentialPurpose.RUN) == (
            credential
        )
        assert (
            await ConnectorCredentialStore(OTHER_USER).get(INTEGRATION, CredentialPurpose.RUN)
            is None
        )


async def test_a_new_dcr_client_is_a_pending_oauth_row_sealed_for_its_user(
    credential_key: None,
) -> None:
    with _rows_in_memory() as rows:
        await DCRRegistrationStore(USER).store(INTEGRATION, {"client_id": "cid", "extra": 1})

    row = rows[(USER, INTEGRATION)]
    assert (row.auth_type, row.status) == (MCPAuthType.OAUTH, MCPCredentialStatus.PENDING)
    assert row.client_registration is not None
    assert "cid" in _opens_for(USER, CredentialColumn.CLIENT_REGISTRATION, row.client_registration)
    with pytest.raises(CredentialUnreadableError):
        _opens_for(OTHER_USER, CredentialColumn.CLIENT_REGISTRATION, row.client_registration)


async def test_a_stored_dcr_client_reads_back_for_its_user(
    credential_key: None,
) -> None:
    with _rows_in_memory():
        await DCRRegistrationStore(USER).store(
            INTEGRATION, {"client_id": "cid", "client_secret": "s"}
        )

        got = await DCRRegistrationStore(USER).get(INTEGRATION, CredentialPurpose.AUTHORIZE)

    assert got == DCRClientRegistration(client_id="cid", client_secret="s")


async def test_the_vault_opens_a_sealed_client_registration_column(
    credential_key: None,
) -> None:
    vault = CredentialVault(USER)
    row = MCPCredential(
        user_id=USER,
        integration_id=INTEGRATION,
        client_registration=await vault.seal(
            INTEGRATION, CredentialColumn.CLIENT_REGISTRATION, "reg"
        ),
    )

    opened = await vault.read(row, CredentialColumn.CLIENT_REGISTRATION, CredentialPurpose.RUN)

    assert opened == "reg"


async def test_the_vault_still_opens_a_credential_stored_before_envelope_encryption(
    credential_key: None,
) -> None:
    legacy = Fernet(TEST_CREDENTIAL_KEY.encode()).encrypt(b"old-token").decode()
    row = MCPCredential(user_id=USER, integration_id=INTEGRATION, access_token=legacy)

    opened_value = await CredentialVault(USER).read(
        row, CredentialColumn.ACCESS_TOKEN, CredentialPurpose.RUN
    )

    assert opened_value == "old-token"


async def test_a_vault_item_never_opens_from_a_pre_envelope_value(credential_key: None) -> None:
    cell = VaultCell(USER, "item-1", VaultField.SECRET)
    legacy = Fernet(TEST_CREDENTIAL_KEY.encode()).encrypt(b"old").decode()

    with pytest.raises(CredentialUnreadableError) as caught:
        await audited_open(cell, legacy, CredentialPurpose.RUN)

    assert caught.value.reason is UnreadableReason.MALFORMED
    assert str(caught.value) == (
        f"the {VaultField.SECRET} of vault item item-1 did not open: {UnreadableReason.MALFORMED}"
    )


async def test_a_pre_envelope_value_that_does_not_open_names_its_cell_and_why(
    credential_key: None,
) -> None:
    cell = CredentialCell(USER, INTEGRATION, CredentialColumn.ACCESS_TOKEN)

    with pytest.raises(CredentialUnreadableError) as caught:
        await audited_open(cell, "not-a-fernet-token", CredentialPurpose.RUN)

    assert str(caught.value) == (
        f"the stored {CredentialColumn.ACCESS_TOKEN} of {INTEGRATION} did not open: "
        f"{UnreadableReason.REJECTED}"
    )
