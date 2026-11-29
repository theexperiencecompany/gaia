"""MCP and connector credentials in PostgreSQL, sealed to their row and column by credential_cipher.

Every write seals in the current format, so a legacy Fernet value is replaced on its row's next
save. Every open is audited, and a value that does not open takes its row out of use.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
import hashlib
import hmac
import json
import secrets
from typing import cast

from pydantic import ValidationError
from sqlalchemy import Select, select

from app.config.settings import settings
from app.constants.cache import (
    OAUTH_DISCOVERY_PREFIX,
    OAUTH_DISCOVERY_TTL,
    OAUTH_EXCLUDED_SCOPES_PREFIX,
    OAUTH_STATE_PREFIX,
    OAUTH_STATE_TTL,
)
from app.constants.log_tags import LogTag
from app.constants.mcp import (
    MCP_OAUTH_BROWSER_COOKIE,
    MCP_OAUTH_GRANT_LOCK_ACQUIRE_TIMEOUT_SECONDS,
    MCP_OAUTH_GRANT_LOCK_LEASE_SECONDS,
    MCP_OAUTH_GRANT_LOCK_MAX_HOLD_SECONDS,
    MCP_OAUTH_GRANT_LOCK_PREFIX,
    MCP_OAUTH_GRANT_LOCK_RENEW_SECONDS,
    OAUTH_BROWSER_NONCE_BYTES,
)
from app.db.postgresql import get_db_session
from app.db.redis import delete_cache, get_and_delete_cache, get_cache, set_cache
from app.models.connector_auth import ConnectorCredential, dump_credential, load_credential
from app.models.db_oauth import MCPAuthType, MCPCredential, MCPCredentialStatus
from app.models.mcp_config import (
    DCRClientRegistration,
    OAuthDiscovery,
    OAuthPendingState,
    OAuthStateOwner,
)
from app.services.mcp.credential_cipher import (
    CredentialCell,
    CredentialColumn,
    CredentialPurpose,
    CredentialUnreadableError,
    KeyRing,
    is_sealed,
)
from app.utils.mcp_oauth_utils import TokenIntrospectionResponse, introspect_token as do_introspect
from app.utils.redis_lock import DistributedLock
from shared.py.wide_events import log

# One message per opened credential, so the audit trail is one query: outcome names the result.
CREDENTIAL_OPENED_AUDIT = "stored credential opened"
CREDENTIAL_OPENED_OK = "ok"
# What a row whose credential did not open says; the reason is in the audit record and the log.
UNREADABLE_CREDENTIAL_MESSAGE = (
    "The stored credential could not be decrypted; reconnect to replace it"
)


class OAuthStateStoreError(RuntimeError):
    """The OAuth state could not be stored, so its callback could never complete."""

    def __init__(self, what: str) -> None:
        super().__init__(f"could not store the OAuth state ({what}) in Redis")


def _oauth_owner_key(state: str) -> str:
    return f"{OAUTH_STATE_PREFIX}:owner:{state}"


def _pending_state(stored: object) -> OAuthPendingState | None:
    """Read a pending state as create_oauth_state wrote it; None when nothing is pending."""
    if not stored:
        return None
    try:
        # set_cache may hand it back already deserialized or still as JSON text
        return (
            OAuthPendingState.model_validate(stored)
            if isinstance(stored, dict)
            else OAuthPendingState.model_validate_json(str(stored))
        )
    except ValidationError:
        # legacy format: the state string alone
        return OAuthPendingState(state=str(stored))


def _oauth_browser_key(state: str) -> str:
    return f"{OAUTH_STATE_PREFIX}:browser:{state}"


def _digest(nonce: str) -> str:
    return hashlib.sha256(nonce.encode()).hexdigest()


async def _forget_state(state: str) -> None:
    await delete_cache(_oauth_owner_key(state))
    await delete_cache(_oauth_browser_key(state))


def oauth_browser_cookie(integration_id: str) -> str:
    """Name the cookie that binds one integration's pending flow to its browser, so two flows never share one."""
    return f"{MCP_OAUTH_BROWSER_COOKIE}_{hashlib.sha256(integration_id.encode()).hexdigest()[:16]}"


async def bind_oauth_state_to_browser(state: str) -> str:
    """Bind a state to the browser that is about to open it; return the nonce that browser keeps as a cookie."""
    nonce = secrets.token_urlsafe(
        OAUTH_BROWSER_NONCE_BYTES
    )  # pragma: no mutate — None is the same 32-byte default
    if not await set_cache(_oauth_browser_key(state), _digest(nonce), ttl=OAUTH_STATE_TTL):
        raise OAuthStateStoreError("browser binding")
    return nonce


async def oauth_state_bound_to_browser(state: str, nonce: str | None) -> bool:
    """Whether nonce is the one the state was bound to when its browser opened it."""
    if not nonce:
        return False
    stored = await get_cache(_oauth_browser_key(state))
    return isinstance(stored, str) and hmac.compare_digest(stored, _digest(nonce))


async def resolve_oauth_state_owner(state: str, integration_id: str) -> str | None:
    """Return the user a state token was minted for, when it was minted for this integration; None otherwise."""
    owner = await get_cache(_oauth_owner_key(state), OAuthStateOwner)
    return owner.user_id if owner is not None and owner.integration_id == integration_id else None


def _key_ring() -> KeyRing:
    return KeyRing.from_settings(
        settings.MCP_ENCRYPTION_KEY, settings.MCP_ENCRYPTION_KEYS, settings.MCP_ENCRYPTION_KEY_ID
    )


def _stored_value(cred: MCPCredential, column: CredentialColumn) -> str | None:
    match column:
        case CredentialColumn.ACCESS_TOKEN:
            return cred.access_token
        case CredentialColumn.REFRESH_TOKEN:
            return cred.refresh_token
        case CredentialColumn.CREDENTIAL:
            return cred.credential
        case CredentialColumn.CLIENT_REGISTRATION:
            return cred.client_registration


def _mark_errored(cred: MCPCredential) -> None:
    """Take a row out of use: every reader treats an errored row as no connection."""
    cred.status = MCPCredentialStatus.ERROR
    cred.error_message = UNREADABLE_CREDENTIAL_MESSAGE


def _is_credential_usable(cred: MCPCredential | None) -> bool:
    if not cred or cred.status != MCPCredentialStatus.CONNECTED:
        return False
    if cred.auth_type == MCPAuthType.NONE:
        return True
    if cred.auth_type == MCPAuthType.BEARER:
        return bool(cred.access_token)
    if cred.auth_type == MCPAuthType.CONNECTOR:
        return bool(cred.credential)
    if cred.refresh_token:
        return True
    expires_at = cred.token_expires_at
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return bool(cred.access_token) and (expires_at is None or expires_at > datetime.now(UTC))


class MCPTokenStore:
    """PostgreSQL-based token storage for MCP credentials."""

    def __init__(self, user_id: str):
        self.user_id = user_id

    def _row(self, integration_id: str) -> Select[tuple[MCPCredential]]:
        return select(MCPCredential).where(
            MCPCredential.user_id == self.user_id,
            MCPCredential.integration_id == integration_id,
        )

    def _cell(self, integration_id: str, column: CredentialColumn) -> CredentialCell:
        return CredentialCell(user_id=self.user_id, integration_id=integration_id, column=column)

    def _seal(self, integration_id: str, column: CredentialColumn, plaintext: str) -> str:
        return _key_ring().seal(self._cell(integration_id, column), plaintext)

    def _open(self, cell: CredentialCell, stored: str, purpose: CredentialPurpose) -> str:
        """Open a stored value and audit the read; an unreadable one is audited, then raises."""
        try:
            opened = _key_ring().open(cell, stored)
        except CredentialUnreadableError as e:
            log.audit(
                CREDENTIAL_OPENED_AUDIT,
                actor=self.user_id,
                integration_id=cell.integration_id,
                column=cell.column,
                purpose=purpose,
                outcome=e.reason,
            )
            log.error(
                f"{LogTag.MCP} Stored credential did not open",
                integration_id=cell.integration_id,
                column=cell.column,
                reason=e.reason,
                error_type=type(e).__name__,
            )
            raise
        log.audit(
            CREDENTIAL_OPENED_AUDIT,
            actor=self.user_id,
            integration_id=cell.integration_id,
            column=cell.column,
            purpose=purpose,
            outcome=CREDENTIAL_OPENED_OK,
            format=opened.format,
            key_id=opened.key_id,
        )
        return opened.plaintext

    async def _read(
        self, cred: MCPCredential, column: CredentialColumn, purpose: CredentialPurpose
    ) -> str | None:
        """Open one column of a row; an unreadable one marks the row errored, then raises."""
        stored = _stored_value(cred, column)
        if not stored:
            return None
        cell = self._cell(cred.integration_id, column)
        try:
            return self._open(cell, stored, purpose)
        except CredentialUnreadableError:
            await self._mark_unreadable(cell, stored)
            raise

    def _open_registration(
        self, cred: MCPCredential, purpose: CredentialPurpose
    ) -> DCRClientRegistration | None:
        """Read a row's DCR registration; a plaintext one predates sealing and is sealed on its row's next save."""
        stored = cred.client_registration
        if not stored:
            return None
        if is_sealed(stored):
            cell = self._cell(cred.integration_id, CredentialColumn.CLIENT_REGISTRATION)
            stored = self._open(cell, stored, purpose)
        # Written by store_dcr_client from an RFC 7591 registration response; only the
        # credential fields are ever read back.
        return DCRClientRegistration.model_validate_json(stored)

    def _seal_legacy_registration(self, cred: MCPCredential) -> None:
        if cred.client_registration and not is_sealed(cred.client_registration):
            cred.client_registration = self._seal(
                cred.integration_id, CredentialColumn.CLIENT_REGISTRATION, cred.client_registration
            )

    async def _drop_unreadable_registration(self, integration_id: str, stored: str) -> None:
        """Take the row out of use and drop its client, so the next connect registers a new one."""
        async with get_db_session() as session:
            cred = (await session.execute(self._row(integration_id))).scalar_one_or_none()
            # A registration stored since the read is not in question.
            if cred is None or cred.client_registration != stored:
                return
            _mark_errored(cred)
            cred.client_registration = None
            await session.commit()

    async def _mark_unreadable(self, cell: CredentialCell, stored: str) -> None:
        async with get_db_session() as session:
            cred = (await session.execute(self._row(cell.integration_id))).scalar_one_or_none()
            # A save since the read replaced the value, and the new one is not in question.
            if cred is None or _stored_value(cred, cell.column) != stored:
                return
            _mark_errored(cred)
            await session.commit()

    async def get_credential(self, integration_id: str) -> MCPCredential | None:
        """Get stored credential for integration."""
        async with get_db_session() as session:
            result = await session.execute(self._row(integration_id))
            return result.scalar_one_or_none()

    async def get_bearer_token(self, integration_id: str, purpose: CredentialPurpose) -> str | None:
        """Get decrypted bearer token."""
        cred = await self.get_credential(integration_id)
        if (
            cred
            and cred.status == MCPCredentialStatus.CONNECTED
            and cred.auth_type == MCPAuthType.BEARER
        ):
            return await self._read(cred, CredentialColumn.ACCESS_TOKEN, purpose)
        return None

    async def get_oauth_token(self, integration_id: str, purpose: CredentialPurpose) -> str | None:
        """Get decrypted OAuth access token if not expired."""
        cred = await self.get_credential(integration_id)
        if not cred:
            log.debug(
                f"{LogTag.MCP} No credential record found in DB", integration_id=integration_id
            )
            return None

        if not cred.access_token:
            log.debug(
                f"{LogTag.MCP} Credential exists but no access_token", integration_id=integration_id
            )
            return None

        if cred.status != MCPCredentialStatus.CONNECTED:
            log.debug(
                f"{LogTag.MCP} Credential status is not 'connected'",
                integration_id=integration_id,
                status=cred.status,
            )
            return None

        # token_expires_at is a timezone-aware column (DateTime(timezone=True)),
        # so compare against timezone-aware UTC.
        if cred.token_expires_at and cred.token_expires_at < datetime.now(UTC):
            log.warning(f"{LogTag.MCP} OAuth token expired for", integration_id=integration_id)
            return None

        return await self._read(cred, CredentialColumn.ACCESS_TOKEN, purpose)

    async def get_refresh_token(
        self, integration_id: str, purpose: CredentialPurpose
    ) -> str | None:
        """Get decrypted refresh token."""
        cred = await self.get_credential(integration_id)
        if cred is None:
            return None
        return await self._read(cred, CredentialColumn.REFRESH_TOKEN, purpose)

    async def has_refresh_token(self, integration_id: str) -> bool:
        """Say whether a refresh token is stored, without opening it."""
        cred = await self.get_credential(integration_id)
        return cred is not None and bool(cred.refresh_token)

    async def get_connector_credential(
        self, integration_id: str, purpose: CredentialPurpose
    ) -> ConnectorCredential | None:
        """Return the user's connector credential while its connection stands, else None."""
        cred = await self.get_credential(integration_id)
        if (
            cred is None
            or cred.status != MCPCredentialStatus.CONNECTED
            or cred.auth_type != MCPAuthType.CONNECTOR
        ):
            return None
        stored = await self._read(cred, CredentialColumn.CREDENTIAL, purpose)
        return None if stored is None else load_credential(stored)

    async def store_connector_credential(
        self, integration_id: str, credential: ConnectorCredential
    ) -> None:
        """Store a connector credential as the user's one connection to it, replacing any before."""
        sealed = self._seal(
            integration_id, CredentialColumn.CREDENTIAL, dump_credential(credential)
        )
        async with get_db_session() as session:
            cred = (await session.execute(self._row(integration_id))).scalar_one_or_none()
            if cred is None:
                cred = MCPCredential(
                    user_id=self.user_id,
                    integration_id=integration_id,
                    auth_type=MCPAuthType.CONNECTOR,
                )
            cred.auth_type = MCPAuthType.CONNECTOR
            cred.credential = sealed
            cred.access_token = None
            cred.refresh_token = None
            cred.token_expires_at = None
            cred.status = MCPCredentialStatus.CONNECTED
            cred.connected_at = datetime.now(UTC)
            cred.error_message = None
            session.add(cred)
            await session.commit()
        log.info(f"{LogTag.MCP} Stored connector credential", integration_id=integration_id)

    async def store_bearer_token(self, integration_id: str, token: str) -> None:
        """Store encrypted bearer token."""
        encrypted = self._seal(integration_id, CredentialColumn.ACCESS_TOKEN, token)
        now = datetime.now(UTC)

        async with get_db_session() as session:
            result = await session.execute(self._row(integration_id))
            cred: MCPCredential | None = result.scalar_one_or_none()

            if cred:
                cred.access_token = encrypted
                cred.status = MCPCredentialStatus.CONNECTED
                cred.connected_at = now
                cred.error_message = None
                session.add(cred)
            else:
                cred = MCPCredential(
                    user_id=self.user_id,
                    integration_id=integration_id,
                    auth_type=MCPAuthType.BEARER,
                    access_token=encrypted,
                    status=MCPCredentialStatus.CONNECTED,
                    connected_at=now,
                )
                session.add(cred)
            await session.commit()
            log.info(f"{LogTag.MCP} Stored bearer token for", integration_id=integration_id)

    async def store_oauth_tokens(
        self,
        integration_id: str,
        access_token: str,
        refresh_token: str | None = None,
        expires_at: datetime | None = None,
    ) -> None:
        """Store encrypted OAuth tokens."""
        encrypted_access = self._seal(integration_id, CredentialColumn.ACCESS_TOKEN, access_token)
        encrypted_refresh = (
            self._seal(integration_id, CredentialColumn.REFRESH_TOKEN, refresh_token)
            if refresh_token
            else None
        )
        now = datetime.now(UTC)

        async with get_db_session() as session:
            result = await session.execute(self._row(integration_id))
            cred: MCPCredential | None = result.scalar_one_or_none()

            if cred:
                cred.access_token = encrypted_access
                cred.refresh_token = encrypted_refresh
                cred.token_expires_at = expires_at
                self._seal_legacy_registration(cred)
                # Set status to connected so get_oauth_token() can retrieve it
                cred.status = MCPCredentialStatus.CONNECTED
                cred.connected_at = now
                cred.error_message = None
                session.add(cred)
            else:
                cred = MCPCredential(
                    user_id=self.user_id,
                    integration_id=integration_id,
                    auth_type=MCPAuthType.OAUTH,
                    access_token=encrypted_access,
                    refresh_token=encrypted_refresh,
                    token_expires_at=expires_at,
                    status=MCPCredentialStatus.CONNECTED,  # Required for get_oauth_token() to work
                    connected_at=now,
                )
                session.add(cred)
            await session.commit()
            log.info(f"{LogTag.MCP} Stored OAuth tokens for", integration_id=integration_id)

    async def store_unauthenticated(self, integration_id: str) -> None:
        """Store connection for unauthenticated MCP.

        Creates a credential record to track that this integration exists.
        Connection status is managed in MongoDB user_integrations, not here.
        """
        async with get_db_session() as session:
            result = await session.execute(self._row(integration_id))
            cred = result.scalar_one_or_none()

            if not cred:
                # Only create if doesn't exist - no status updates needed
                cred = MCPCredential(
                    user_id=self.user_id,
                    integration_id=integration_id,
                    auth_type=MCPAuthType.NONE,
                    status=MCPCredentialStatus.CONNECTED,  # Ready to use immediately
                )
                session.add(cred)
                await session.commit()
                log.info(
                    f"{LogTag.MCP} Created credential record for unauthenticated",
                    integration_id=integration_id,
                )

    async def create_oauth_state(self, integration_id: str, code_verifier: str) -> str:
        """Create OAuth state and PKCE code_verifier for CSRF protection, stored in Redis with TTL.

        PostgreSQL only stores the PKCE state for the flow; connection status
        lives in MongoDB user_integrations.
        """
        state = secrets.token_urlsafe(32)

        # Store state and code_verifier together in Redis
        # IMPORTANT: Pass dict directly - set_cache handles serialization via TypeAdapter.
        # Pre-serializing with json.dumps() causes double-encoding, breaking code_verifier retrieval.
        cache_key = f"{OAUTH_STATE_PREFIX}:{self.user_id}:{integration_id}"
        state_data: dict[str, str] = {"state": state, "code_verifier": code_verifier}
        # A new flow replaces the pending one, so the replaced state must stop resolving too.
        if (replaced := _pending_state(await get_cache(cache_key))) is not None:
            await _forget_state(replaced.state)
        # The callback arrives from a browser with no GAIA session (a link opened from a
        # chat app), so the state token itself has to say whose flow it belongs to.
        stored = await set_cache(cache_key, state_data, ttl=OAUTH_STATE_TTL) and await set_cache(
            _oauth_owner_key(state),
            OAuthStateOwner(user_id=self.user_id, integration_id=integration_id),
            ttl=OAUTH_STATE_TTL,
            model=OAuthStateOwner,
        )
        if not stored:
            raise OAuthStateStoreError(integration_id)
        return state

    async def verify_oauth_state(self, integration_id: str, state: str) -> tuple[bool, str | None]:
        """
        Verify OAuth state matches stored state.

        Uses atomic get-and-delete to prevent replay attacks (Issue 5.2 fix).
        Returns (is_valid, code_verifier) tuple.
        """
        cache_key = f"{OAUTH_STATE_PREFIX}:{self.user_id}:{integration_id}"
        # Atomic get-and-delete prevents race condition where two callbacks
        # could both validate before either deletes the state
        stored_data = await get_and_delete_cache(cache_key)
        await _forget_state(state)

        pending = _pending_state(stored_data)
        if pending is None:
            return False, None

        if pending.state and pending.state == state:
            return True, pending.code_verifier
        return False, None

    def grant_lock(self, integration_id: str) -> DistributedLock:
        """Return the cross-replica lock a refresh and a delete of this OAuth grant both hold."""
        return DistributedLock(
            f"{MCP_OAUTH_GRANT_LOCK_PREFIX}{self.user_id}:{integration_id}",
            lease_seconds=MCP_OAUTH_GRANT_LOCK_LEASE_SECONDS,
            acquire_timeout_seconds=MCP_OAUTH_GRANT_LOCK_ACQUIRE_TIMEOUT_SECONDS,
            renew_seconds=MCP_OAUTH_GRANT_LOCK_RENEW_SECONDS,
            max_hold_seconds=MCP_OAUTH_GRANT_LOCK_MAX_HOLD_SECONDS,
        )

    async def delete_credentials(self, integration_id: str) -> None:
        """Delete credentials for integration (disconnect), after any refresh in flight has stored."""
        # A disconnect must win even when the lease cannot be taken; hold() logs that case.
        async with self.grant_lock(integration_id).hold(), get_db_session() as session:
            result = await session.execute(self._row(integration_id))
            cred = result.scalar_one_or_none()
            if cred:
                await session.delete(cred)
                await session.commit()
                log.info(f"{LogTag.MCP} Deleted MCP credentials for", integration_id=integration_id)

    async def forget_rejected_grant(
        self, integration_id: str, refresh_token: str, client_id: str | None = None
    ) -> None:
        """Drop a grant its refresh had rejected, and the registered client when client_id names it.

        A refresh runs only once the access token expired or was rejected, so the access
        token goes with the refresh token. Each is cleared only if it is still what the
        refresh sent, so a reconnect that stored new credentials meanwhile keeps them.
        """
        async with get_db_session() as session:
            result = await session.execute(self._row(integration_id).with_for_update())
            cred = result.scalar_one_or_none()
            if not cred or not cred.refresh_token:
                return
            cell = self._cell(integration_id, CredentialColumn.REFRESH_TOKEN)
            try:
                stored_refresh = self._open(cell, cred.refresh_token, CredentialPurpose.REFRESH)
            except CredentialUnreadableError:
                # Marked here, under the row lock this session holds.
                _mark_errored(cred)
                await session.commit()
                raise
            if stored_refresh != refresh_token:
                return
            cred.access_token = None
            cred.refresh_token = None
            cred.token_expires_at = None
            if client_id is not None and cred.client_registration:
                try:
                    registered = self._open_registration(cred, CredentialPurpose.REFRESH)
                except CredentialUnreadableError:
                    # Audited and logged by the open; an unreadable client is no client to keep.
                    registered = None
                if registered is None or registered.client_id == client_id:
                    cred.client_registration = None
            session.add(cred)
            await session.commit()
            log.info(
                f"{LogTag.MCP} Forgot rejected OAuth grant",
                integration_id=integration_id,
                client_forgotten=cred.client_registration is None,
            )

    async def is_connected(self, integration_id: str) -> bool:
        """Check whether a connected credential can be used or refreshed."""
        cred = await self.get_credential(integration_id)
        return _is_credential_usable(cred)

    async def get_credentials_map(self, integration_ids: list[str]) -> dict[str, MCPCredential]:
        """Fetch credentials for several integrations in one query."""
        if not integration_ids:
            return {}
        async with get_db_session() as session:
            result = await session.execute(
                select(MCPCredential).where(
                    MCPCredential.user_id == self.user_id,
                    MCPCredential.integration_id.in_(integration_ids),
                )
            )
            rows = result.scalars().all()
        return {row.integration_id: row for row in rows}

    async def are_connected(self, integration_ids: list[str]) -> dict[str, bool]:
        """Batch version of is_connected: one query, in-memory evaluation."""
        if not integration_ids:
            return {}
        creds = await self.get_credentials_map(integration_ids)
        return {
            integration_id: _is_credential_usable(creds.get(integration_id))
            for integration_id in integration_ids
        }

    async def get_dcr_client(
        self, integration_id: str, purpose: CredentialPurpose
    ) -> DCRClientRegistration | None:
        """Return the stored DCR client; one that does not open is dropped, so the next connect registers anew."""
        cred = await self.get_credential(integration_id)
        if cred is None or not cred.client_registration:
            return None
        try:
            return self._open_registration(cred, purpose)
        except ValidationError:
            return None
        except CredentialUnreadableError:
            await self._drop_unreadable_registration(integration_id, cred.client_registration)
            return None

    async def delete_dcr_client(self, integration_id: str) -> None:
        """Delete stored DCR client registration.

        Clears the client_registration field so the next OAuth flow
        performs fresh Dynamic Client Registration instead of reusing
        a potentially revoked/invalid client_id.
        """
        async with get_db_session() as session:
            result = await session.execute(self._row(integration_id))
            cred = result.scalar_one_or_none()
            if cred and cred.client_registration:
                cred.client_registration = None
                session.add(cred)
                await session.commit()
                log.info(f"{LogTag.MCP} Deleted DCR client for", integration_id=integration_id)

    async def store_dcr_client(self, integration_id: str, dcr_data: Mapping[str, object]) -> None:
        """Store DCR client registration from dynamic registration.

        The whole RFC 7591 response is persisted verbatim — servers return
        arbitrary extra metadata alongside the credentials — so the write side
        stays an open JSON object. Reads go through DCRClientRegistration.
        """
        sealed = self._seal(
            integration_id, CredentialColumn.CLIENT_REGISTRATION, json.dumps(dict(dcr_data))
        )
        async with get_db_session() as session:
            result = await session.execute(self._row(integration_id))
            cred = result.scalar_one_or_none()

            if cred:
                cred.client_registration = sealed
                session.add(cred)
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

    async def store_oauth_discovery(self, integration_id: str, discovery: OAuthDiscovery) -> None:
        """Cache OAuth discovery data in Redis for 24 hours.

        Global per integration (key: mcp_oauth_discovery:{integration_id}, no
        user_id) since discovery data is the same for all users; per-user DCR
        client_id is stored separately in PostgreSQL.
        """
        cache_key = f"{OAUTH_DISCOVERY_PREFIX}:{integration_id}"
        await set_cache(cache_key, discovery.model_dump(mode="json"), ttl=OAUTH_DISCOVERY_TTL)
        log.info(f"{LogTag.MCP} Cached OAuth discovery for", integration_id=integration_id)

    async def get_oauth_discovery(self, integration_id: str) -> OAuthDiscovery | None:
        """Get cached OAuth discovery data from Redis."""
        cache_key = f"{OAUTH_DISCOVERY_PREFIX}:{integration_id}"
        cached = await get_cache(cache_key)
        if cached and isinstance(cached, dict):
            return OAuthDiscovery.model_validate(cached)
        return None

    async def store_oauth_nonce(self, integration_id: str, nonce: str) -> None:
        """
        Store OIDC nonce for validation in callback.

        Per OpenID Connect spec, the nonce is used to associate a client session
        with an ID Token and to mitigate replay attacks.

        TTL: Same as OAuth state (10 minutes)
        """
        cache_key = f"mcp_oauth_nonce:{self.user_id}:{integration_id}"
        await set_cache(cache_key, nonce, ttl=OAUTH_STATE_TTL)
        log.debug(f"{LogTag.MCP} Stored OIDC nonce for", integration_id=integration_id)

    async def get_and_delete_oauth_nonce(self, integration_id: str) -> str | None:
        """
        Get and delete OIDC nonce (atomic operation).

        Returns the nonce if found, None otherwise.
        """
        cache_key = f"mcp_oauth_nonce:{self.user_id}:{integration_id}"
        return cast(str | None, await get_and_delete_cache(cache_key))

    async def get_excluded_scopes(self, integration_id: str) -> set[str]:
        """
        Get scopes the auth server rejected with invalid_scope.

        Accumulated within a single OAuth flow (TTL-bounded) so each
        re-authorization retry drops the offending scope(s) and converges.
        """
        cache_key = f"{OAUTH_EXCLUDED_SCOPES_PREFIX}:{self.user_id}:{integration_id}"
        cached = cast(list[str] | None, await get_cache(cache_key))
        return set(cached) if cached else set()

    async def add_excluded_scopes(self, integration_id: str, scopes: set[str]) -> set[str]:
        """Add rejected scopes to the exclusion set; returns the merged set."""
        merged = await self.get_excluded_scopes(integration_id) | scopes
        cache_key = f"{OAUTH_EXCLUDED_SCOPES_PREFIX}:{self.user_id}:{integration_id}"
        await set_cache(cache_key, sorted(merged), ttl=OAUTH_STATE_TTL)
        return merged

    async def clear_excluded_scopes(self, integration_id: str) -> None:
        """Clear the exclusion set after a successful or abandoned OAuth flow."""
        cache_key = f"{OAUTH_EXCLUDED_SCOPES_PREFIX}:{self.user_id}:{integration_id}"
        await get_and_delete_cache(cache_key)

    async def introspect_token(
        self,
        integration_id: str,
        client_id: str | None = None,
        client_secret: str | None = None,
    ) -> TokenIntrospectionResponse | None:
        """
        Introspect token at authorization server per RFC 7662.

        Returns introspection response with 'active' field, or None if failed.
        """
        discovery = await self.get_oauth_discovery(integration_id)
        if not discovery:
            return None

        introspection_endpoint = discovery.as_metadata.introspection_endpoint
        if not introspection_endpoint:
            return None

        access_token = await self.get_oauth_token(integration_id, CredentialPurpose.VERIFY)
        if not access_token:
            return None

        return await do_introspect(
            introspection_endpoint=str(introspection_endpoint),
            token=access_token,
            token_type_hint="access_token",  # nosec B106 - OAuth token type hint, not a password
            client_id=client_id,
            client_secret=client_secret,
        )
