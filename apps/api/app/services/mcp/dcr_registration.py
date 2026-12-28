"""A user's sealed Dynamic Client Registration (RFC 7591) for each MCP integration."""

from collections.abc import Mapping
import json

from pydantic import ValidationError

from app.constants.log_tags import LogTag
from app.db.repositories.mcp_credentials import mcp_credentials_repository
from app.db.tables.oauth import MCPCredential
from app.models.mcp_config import DCRClientRegistration
from app.services.mcp.credential_cipher import (
    CredentialColumn,
    CredentialPurpose,
    CredentialUnreadableError,
    is_sealed,
)
from app.services.mcp.credential_vault import CredentialVault, SealedRow, is_damaged
from shared.py.wide_events import log


def open_registration(
    vault: CredentialVault, cred: SealedRow, purpose: CredentialPurpose
) -> DCRClientRegistration | None:
    """Read a row's DCR registration; a plaintext one predates sealing and is sealed on its row's next save."""
    stored = cred.client_registration
    if not stored:
        return None
    if is_sealed(stored):
        cell = vault.cell(cred.integration_id, CredentialColumn.CLIENT_REGISTRATION)
        stored = vault.open(cell, stored, purpose)
    # Written by store from an RFC 7591 registration response; only the credential fields are read back.
    return DCRClientRegistration.model_validate_json(stored)


def seal_legacy_registration(vault: CredentialVault, cred: MCPCredential) -> None:
    if cred.client_registration and not is_sealed(cred.client_registration):
        cred.client_registration = vault.seal(
            cred.integration_id, CredentialColumn.CLIENT_REGISTRATION, cred.client_registration
        )


class DCRRegistrationStore:
    """Reads, stores and deletes the registered OAuth client of a user's integration."""

    def __init__(self, user_id: str) -> None:
        self.user_id = user_id
        self._vault = CredentialVault(user_id)

    async def _drop_damaged(self, integration_id: str, stored: str) -> None:
        """Take the row out of use and drop its client, so the next connect registers a new one."""
        await mcp_credentials_repository.mark_unreadable(
            self.user_id,
            integration_id,
            CredentialColumn.CLIENT_REGISTRATION.value,
            stored,
            drop=True,
        )

    async def get(
        self, integration_id: str, purpose: CredentialPurpose
    ) -> DCRClientRegistration | None:
        """Return the stored client; a damaged one is dropped so the next connect registers anew.

        One unreadable for any other reason (key setup, binding) may be fine under the right
        configuration: a user signing in again gets None and registers anew, any other read raises.
        """
        cred = await mcp_credentials_repository.get_for_integration(self.user_id, integration_id)
        if cred is None or not cred.client_registration:
            return None
        stored = cred.client_registration
        try:
            return open_registration(self._vault, cred, purpose)
        except ValidationError as e:
            log.error(
                f"{LogTag.MCP} Stored DCR client is not a registration",
                integration_id=integration_id,
                error_type=type(e).__name__,
            )
        except CredentialUnreadableError as e:
            if not is_damaged(e):
                if purpose is CredentialPurpose.AUTHORIZE:
                    return None
                raise
        await self._drop_damaged(integration_id, stored)
        return None

    async def delete(self, integration_id: str) -> None:
        """Clear the registration so the next OAuth flow registers afresh instead of reusing a revoked client_id."""
        if await mcp_credentials_repository.clear_registration(self.user_id, integration_id):
            log.info(f"{LogTag.MCP} Deleted DCR client for", integration_id=integration_id)

    async def store(self, integration_id: str, dcr_data: Mapping[str, object]) -> None:
        """Store the whole RFC 7591 response verbatim; servers return arbitrary extra metadata."""
        sealed = self._vault.seal(
            integration_id, CredentialColumn.CLIENT_REGISTRATION, json.dumps(dict(dcr_data))
        )
        await mcp_credentials_repository.store_registration(self.user_id, integration_id, sealed)
        log.info(f"{LogTag.MCP} Stored DCR client for", integration_id=integration_id)
