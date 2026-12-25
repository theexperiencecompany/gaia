"""A credential is sealed for the user it belongs to: no other user's cell opens it."""

from unittest.mock import patch

from cryptography.fernet import Fernet
import pytest

from app.db.tables.oauth import MCPCredential
from app.models.connector_credentials import (
    KeyCredential,
)
from app.models.mcp_config import DCRClientRegistration
from app.models.oauth_models import MCPAuthType, MCPCredentialStatus
from app.services.mcp import credential_cipher, credential_vault
from app.services.mcp.connector_credential_store import ConnectorCredentialStore
from app.services.mcp.credential_cipher import (
    CredentialCell,
    CredentialColumn,
    CredentialPurpose,
    CredentialUnreadableError,
)
from app.services.mcp.credential_vault import CredentialVault, _key_ring
from app.services.mcp.dcr_registration import DCRRegistrationStore
from tests.credential_tables import CredentialRows

USER = "507f1f77bcf86cd799439011"
OTHER_USER = "507f1f77bcf86cd799439012"
INTEGRATION = "c0ffee00-0000-4000-8000-000000000007"


def _opens_for(user_id: str, column: CredentialColumn, sealed: str) -> str:
    cell = CredentialCell(user_id=user_id, integration_id=INTEGRATION, column=column)
    return _key_ring().open(cell, sealed).plaintext


async def test_a_connector_credential_is_sealed_for_the_user_who_stored_it(
    credential_key: None,
) -> None:
    async with CredentialRows().serving() as db:
        await ConnectorCredentialStore(USER).store(
            INTEGRATION, KeyCredential(values={"token": "ghp_secret"})
        )

    [row] = db.rows
    assert row.user_id == USER
    sealed = row.credential
    assert sealed is not None
    assert "ghp_secret" in _opens_for(USER, CredentialColumn.CREDENTIAL, sealed)
    with pytest.raises(CredentialUnreadableError):
        _opens_for(OTHER_USER, CredentialColumn.CREDENTIAL, sealed)


async def test_a_stored_connector_credential_reads_back_for_its_user(
    credential_key: None,
) -> None:
    credential = KeyCredential(values={"token": "ghp_secret"})
    async with CredentialRows().serving():
        await ConnectorCredentialStore(USER).store(INTEGRATION, credential)

        assert await ConnectorCredentialStore(USER).get(INTEGRATION, CredentialPurpose.RUN) == (
            credential
        )
        assert (
            await ConnectorCredentialStore(OTHER_USER).get(INTEGRATION, CredentialPurpose.RUN)
            is None
        )


async def test_a_new_dcr_client_is_a_pending_oauth_row_the_previous_release_can_read(
    credential_key: None,
) -> None:
    async with CredentialRows().serving() as db:
        await DCRRegistrationStore(USER).store(INTEGRATION, {"client_id": "cid", "extra": 1})

    [row] = db.rows
    assert row.user_id == USER
    assert (row.auth_type, row.status) == (MCPAuthType.OAUTH, MCPCredentialStatus.PENDING)
    assert row.client_registration == '{"client_id": "cid", "extra": 1}'


async def test_a_stored_dcr_client_reads_back_for_its_user(
    credential_key: None,
) -> None:
    async with CredentialRows().serving():
        await DCRRegistrationStore(USER).store(
            INTEGRATION, {"client_id": "cid", "client_secret": "s"}
        )

        got = await DCRRegistrationStore(USER).get(INTEGRATION, CredentialPurpose.AUTHORIZE)

    assert got == DCRClientRegistration(client_id="cid", client_secret="s")


def _sealed_registration(value: str) -> str:
    """Seal a registration as the release after this one writes it."""
    with patch.object(credential_cipher, "READ_BY_PREVIOUS_RELEASE", frozenset()):
        return CredentialVault(USER).seal(INTEGRATION, CredentialColumn.CLIENT_REGISTRATION, value)


@pytest.mark.parametrize("purpose", [CredentialPurpose.AUTHORIZE, CredentialPurpose.REFRESH])
async def test_a_client_sealed_under_a_lost_key_blocks_a_refresh_but_never_a_new_sign_in(
    credential_key: None, monkeypatch: pytest.MonkeyPatch, purpose: CredentialPurpose
) -> None:
    sealed = _sealed_registration('{"client_id": "cid"}')
    row = MCPCredential(
        user_id=USER,
        integration_id=INTEGRATION,
        auth_type=MCPAuthType.OAUTH,
        status=MCPCredentialStatus.PENDING,
        client_registration=sealed,
    )
    monkeypatch.setattr(
        credential_vault.settings, "MCP_ENCRYPTION_KEY", Fernet.generate_key().decode()
    )
    async with CredentialRows(row).serving() as db:
        reading = DCRRegistrationStore(USER).get(INTEGRATION, purpose)
        if purpose is CredentialPurpose.AUTHORIZE:
            assert await reading is None
        else:
            with pytest.raises(CredentialUnreadableError):
                await reading

    assert db.rows[0].client_registration == sealed


async def test_the_vault_opens_a_sealed_client_registration_column(
    credential_key: None,
) -> None:
    vault = CredentialVault(USER)
    row = MCPCredential(
        user_id=USER,
        integration_id=INTEGRATION,
        client_registration=_sealed_registration("reg"),
    )

    opened = await vault.read(row, CredentialColumn.CLIENT_REGISTRATION, CredentialPurpose.RUN)

    assert opened == "reg"
