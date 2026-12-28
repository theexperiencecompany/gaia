"""A user's stored connector credential: read only under an approving connect, kept current after a CLI rewrites it."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import ClassVar
from unittest.mock import AsyncMock, MagicMock, patch

from app.constants.integrations import IntegrationStatus
from app.constants.log_tags import LogTag
from app.models.connector_credentials import (
    CliLoginCredential,
    ConnectorCredential,
    KeyCredential,
)
from app.models.connector_models import ConnectorSpec
from app.models.integration_models import UserIntegrationDocument
from app.services.connectors.credentials import (
    approved_credential,
    keep_login_current,
)
from app.services.mcp.credential_cipher import CredentialPurpose
from tests.connector_factories import approval_of, make_connector_spec

SECRET = "re_live_9f8e7d6c5b4a3210fedcba"  # pragma: allowlist secret
MODULE = "app.services.connectors.credentials"
OWNER = "507f1f77bcf86cd799439011"
OTHER_USER = "507f1f77bcf86cd799439012"
CONNECTOR_ID = "c0ffee00-0000-4000-8000-000000000009"
CREDENTIAL = KeyCredential(values={"token": SECRET})


class _KeyStore:
    """ConnectorCredentialStore keyed by the user it is opened for, as the real one is."""

    def __init__(self, user_id: str) -> None:
        self.user_id = user_id

    async def get(
        self, integration_id: str, purpose: CredentialPurpose
    ) -> ConnectorCredential | None:
        stored = {(OWNER, CONNECTOR_ID, CredentialPurpose.RUN): CREDENTIAL}
        return stored.get((self.user_id, integration_id, purpose))


async def _approved_credential_for(
    user_id: str, approved: ConnectorSpec
) -> ConnectorCredential | None:
    records = {
        (OWNER, CONNECTOR_ID): UserIntegrationDocument(
            user_id=OWNER,
            integration_id=CONNECTOR_ID,
            status=IntegrationStatus.CONNECTED,
            approved_connector=approval_of(approved),
        )
    }
    with (
        patch(
            f"{MODULE}.user_integration_repository.get_for_user",
            AsyncMock(side_effect=lambda user, connector: records.get((user, connector))),
        ),
        patch(f"{MODULE}.ConnectorCredentialStore", _KeyStore),
    ):
        return await approved_credential(user_id, CONNECTOR_ID, make_connector_spec("cli"))


_USED = CliLoginCredential(files={"~/.config/gh/hosts.yml": b"oauth_token: gho_old"})
_REFRESHED = CliLoginCredential(files={"~/.config/gh/hosts.yml": b"oauth_token: gho_new"})


class _UserStore:
    """Credential store and lock per user, sharing one vault, recording every lock it holds."""

    vault: ClassVar[dict[tuple[str, str], ConnectorCredential]] = {}
    locks: ClassVar[list[tuple[str, str, str]]] = []

    def __init__(self, user_id: str) -> None:
        self.user_id = user_id

    async def get(
        self, integration_id: str, purpose: CredentialPurpose
    ) -> ConnectorCredential | None:
        if purpose is not CredentialPurpose.REFRESH:
            return None
        return self.vault.get((self.user_id, integration_id))

    async def store(self, integration_id: str, credential: ConnectorCredential) -> None:
        self.locks.append((self.user_id, integration_id, "write"))
        self.vault[(self.user_id, integration_id)] = credential

    def grant_lock(self, integration_id: str) -> MagicMock:
        @asynccontextmanager
        async def hold() -> AsyncGenerator[None]:
            self.locks.append((self.user_id, integration_id, "acquired"))
            yield
            self.locks.append((self.user_id, integration_id, "released"))

        return MagicMock(hold=hold)


async def _keep_current(held: ConnectorCredential) -> MagicMock:
    _UserStore.vault = {
        (OWNER, CONNECTOR_ID): held,
        (OTHER_USER, CONNECTOR_ID): _USED,
    }
    _UserStore.locks = []
    with (
        patch(f"{MODULE}.MCPTokenStore", _UserStore),
        patch(f"{MODULE}.ConnectorCredentialStore", _UserStore),
        patch(f"{MODULE}.log") as log,
    ):
        await keep_login_current(OWNER, CONNECTOR_ID, _USED, _REFRESHED)
    return log


async def test_a_login_the_cli_rewrote_replaces_the_one_the_call_used() -> None:
    log = await _keep_current(_USED)

    assert _UserStore.vault == {
        (OWNER, CONNECTOR_ID): _REFRESHED,
        (OTHER_USER, CONNECTOR_ID): _USED,
    }
    # The write happens while the lock a disconnect takes is held.
    assert _UserStore.locks == [
        (OWNER, CONNECTOR_ID, "acquired"),
        (OWNER, CONNECTOR_ID, "write"),
        (OWNER, CONNECTOR_ID, "released"),
    ]
    log.set_ns.assert_called_once_with("connector", login_refresh="stored")
    log.info.assert_called_once_with(
        f"{LogTag.INTEGRATION} Connector login refreshed by its CLI", connector_id=CONNECTOR_ID
    )


async def test_a_reconnect_since_the_call_is_never_overwritten_by_its_refresh() -> None:
    log = await _keep_current(CREDENTIAL)

    assert _UserStore.vault[(OWNER, CONNECTOR_ID)] == CREDENTIAL
    log.set_ns.assert_called_once_with("connector", login_refresh="superseded")
    log.info.assert_not_called()


async def test_the_credential_comes_back_only_for_the_user_whose_connect_approved_this_spec() -> (
    None
):
    spec = make_connector_spec("cli")
    older = spec.model_copy(update={"capability": "What an older spec said"})

    assert await _approved_credential_for(OWNER, spec) == CREDENTIAL
    assert await _approved_credential_for(OTHER_USER, spec) is None
    assert await _approved_credential_for(OWNER, older) is None
