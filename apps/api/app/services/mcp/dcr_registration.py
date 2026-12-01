"""A user's sealed Dynamic Client Registration (RFC 7591) for each MCP integration."""

from collections.abc import Mapping
import json

from pydantic import ValidationError

from app.constants.log_tags import LogTag
from app.db.postgresql import get_db_session
from app.models.db_oauth import MCPAuthType, MCPCredential, MCPCredentialStatus
from app.models.mcp_config import DCRClientRegistration
from app.services.mcp.credential_cipher import (
    CredentialColumn,
    CredentialPurpose,
    CredentialUnreadableError,
)
from app.services.mcp.credential_vault import (
    CredentialVault,
    audited_open,
    credential_row,
    is_damaged,
    mark_errored,
)
from shared.py.wide_events import log


def _is_plaintext(stored: str) -> bool:
    """Whether a registration predates sealing: the RFC 7591 response's JSON as it came."""
    return stored.startswith("{")


async def open_registration(
    vault: CredentialVault, cred: MCPCredential, purpose: CredentialPurpose
) -> DCRClientRegistration | None:
    """Read a row's DCR registration; a plaintext one predates sealing and is sealed on its row's next save."""
    stored = cred.client_registration
    if not stored:
        return None
    if not _is_plaintext(stored):
        cell = vault.cell(cred.integration_id, CredentialColumn.CLIENT_REGISTRATION)
        stored = await audited_open(cell, stored, purpose)
    # Written by store from an RFC 7591 registration response; only the credential fields are read back.
    return DCRClientRegistration.model_validate_json(stored)


async def seal_legacy_registration(vault: CredentialVault, cred: MCPCredential) -> None:
    if cred.client_registration and _is_plaintext(cred.client_registration):
        cred.client_registration = await vault.seal(
            cred.integration_id, CredentialColumn.CLIENT_REGISTRATION, cred.client_registration
        )


class DCRRegistrationStore:
    """Reads, stores and deletes the registered OAuth client of a user's integration."""

    def __init__(self, user_id: str):
        self.user_id = user_id
        self._vault = CredentialVault(user_id)

    async def _drop_damaged(self, integration_id: str, stored: str) -> None:
        """Take the row out of use and drop its client, so the next connect registers a new one."""
        async with get_db_session() as session:
            cred = (
                await session.execute(credential_row(self.user_id, integration_id))
            ).scalar_one_or_none()
            # A registration stored since the read is not in question.
            if cred is None or cred.client_registration != stored:
                return
            mark_errored(cred)
            cred.client_registration = None
            await session.commit()

    async def get(
        self, integration_id: str, purpose: CredentialPurpose
    ) -> DCRClientRegistration | None:
        """Return the stored client; a damaged one is dropped so the next connect registers anew.

        A registration unreadable for any other reason (key setup, binding) raises and leaves the
        row alone: the value may be fine under the right configuration.
        """
        async with get_db_session() as session:
            cred = (
                await session.execute(credential_row(self.user_id, integration_id))
            ).scalar_one_or_none()
        if cred is None or not cred.client_registration:
            return None
        stored = cred.client_registration
        try:
            return await open_registration(self._vault, cred, purpose)
        except ValidationError as e:
            log.error(
                f"{LogTag.MCP} Stored DCR client is not a registration",
                integration_id=integration_id,
                error_type=type(e).__name__,
            )
        except CredentialUnreadableError as e:
            if not is_damaged(e):
                raise
        await self._drop_damaged(integration_id, stored)
        return None

    async def delete(self, integration_id: str) -> None:
        """Clear the registration so the next OAuth flow registers afresh instead of reusing a revoked client_id."""
        async with get_db_session() as session:
            cred = (
                await session.execute(credential_row(self.user_id, integration_id))
            ).scalar_one_or_none()
            if cred and cred.client_registration:
                cred.client_registration = None
                session.add(cred)
                await session.commit()
                log.info(f"{LogTag.MCP} Deleted DCR client for", integration_id=integration_id)

    async def store(self, integration_id: str, dcr_data: Mapping[str, object]) -> None:
        """Store the whole RFC 7591 response verbatim; servers return arbitrary extra metadata."""
        sealed = await self._vault.seal(
            integration_id, CredentialColumn.CLIENT_REGISTRATION, json.dumps(dict(dcr_data))
        )
        async with get_db_session() as session:
            cred = (
                await session.execute(credential_row(self.user_id, integration_id))
            ).scalar_one_or_none()
            if cred:
                cred.client_registration = sealed
            else:
                cred = MCPCredential(
                    user_id=self.user_id,
                    integration_id=integration_id,
                    auth_type=MCPAuthType.OAUTH,
                    status=MCPCredentialStatus.PENDING,
                    client_registration=sealed,
                )
            session.add(cred)
            await session.commit()
            log.info(f"{LogTag.MCP} Stored DCR client for", integration_id=integration_id)
