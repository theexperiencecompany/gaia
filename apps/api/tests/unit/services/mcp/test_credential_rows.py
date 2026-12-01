"""A credential is sealed for the user it belongs to: no other user's cell opens it."""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from unittest.mock import patch

import pytest

from app.models.connector_auth import KeyCredential
from app.models.db_oauth import MCPAuthType, MCPCredential, MCPCredentialStatus
from app.models.mcp_config import DCRClientRegistration
from app.services.mcp.connector_credential_store import ConnectorCredentialStore
from app.services.mcp.credential_cipher import (
    CredentialCell,
    CredentialColumn,
    CredentialPurpose,
    CredentialUnreadableError,
)
from app.services.mcp.credential_vault import CredentialVault
from app.services.mcp.dcr_registration import DCRRegistrationStore
from tests.credential_helpers import opened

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
