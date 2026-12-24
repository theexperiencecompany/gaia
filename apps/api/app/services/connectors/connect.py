"""Connect a connector: prove the user's credential with the spec's verify call, then store it."""

from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
import json

import regex

from app.constants.connectors import MANAGED_BY_CONNECTOR
from app.constants.integrations import IntegrationStatus
from app.constants.log_tags import LogTag
from app.db.repositories.integrations import integration_repository
from app.db.repositories.mcp_credentials import mcp_credentials_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.connector_auth import (
    AuthKind,
    InvalidConnectorKeyError,
)
from app.models.connector_credentials import (
    ConnectorCredential,
    KeyCredential,
)
from app.models.connector_models import ConnectorSpec, IdentityExtractor
from app.models.integration_models import (
    ApprovedConnector,
    IntegrationAccount,
    IntegrationUpdate,
    new_account_id,
)
from app.schemas.integrations.responses import ConnectIntegrationResponse
from app.services.analytics_service import capture
from app.services.connectors.cli_login_state import forget_login
from app.services.connectors.limits import ConnectorLimitError
from app.services.connectors.selection import ConnectorRunnerUnavailableError
from app.services.connectors.service import (
    CallFailure,
    ConnectorNotFoundError,
    load_connector,
    run_with_credential,
)
from app.services.hil.tool_key import connector_key_prefix
from app.services.integrations.catalog_lookup import is_shipped
from app.services.integrations.hooks import IntegrationConnection
from app.services.integrations.integration_accounts import save_accounts
from app.services.integrations.integration_resolver import ResolvedIntegration
from app.services.integrations.user_integration_status import (
    publish_connected,
    update_user_integration_status,
)
from app.services.integrations.user_integrations import (
    invalidate_user_integration_caches,
    remove_user_integration,
)
from app.services.mcp.connector_credential_store import ConnectorCredentialStore
from app.services.mcp.mcp_token_store import MCPTokenStore
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import (
    IntegrationConnected,
    IntegrationConnectorVerifyFailed,
)
from shared.py.wide_events import log

# Shown when the verify call proves the credential but its output names no account.
_UNNAMED_ACCOUNT = "your account"
_IDENTITY_MAX_CHARS = 80
# The pattern comes from a spec anyone may write: a backtracking one must not hold the worker.
_IDENTITY_REGEX_TIMEOUT_SECONDS = 0.1
# What the copy calls the credential, by how the user connected.
_CREDENTIAL_NOUN = {AuthKind.KEY: "key", AuthKind.CLI_LOGIN: "sign-in"}


def extract_identity(extractor: IdentityExtractor, stdout: str) -> str | None:
    """Return the account the verify output names, by JSON dot path or regex group."""
    if extractor.json_path:
        try:
            value: object = json.loads(stdout)
        except json.JSONDecodeError:
            return None
        for key in extractor.json_path.split("."):
            if isinstance(value, dict):
                value = value.get(key)
            elif isinstance(value, list) and key.isdigit() and int(key) < len(value):
                value = value[int(key)]
            else:
                return None
        return str(value)[:_IDENTITY_MAX_CHARS] if isinstance(value, str | int) else None
    if extractor.regex:
        try:
            match = regex.search(extractor.regex, stdout, timeout=_IDENTITY_REGEX_TIMEOUT_SECONDS)
        except TimeoutError:
            log.warning(f"{LogTag.INTEGRATION} Connector identity regex timed out")
            return None
        return str(match[1])[:_IDENTITY_MAX_CHARS] if match else None
    return None


def failure_copy(name: str, failure: CallFailure, kind: AuthKind, secret_fields: int = 1) -> str:
    """Say in one short sentence why the credential could not be verified."""
    noun = _CREDENTIAL_NOUN[kind]
    match failure:
        case CallFailure.AUTH:
            if kind is AuthKind.CLI_LOGIN:
                return f"{name} didn't accept the sign-in. Sign in again."
            if secret_fields > 1:
                return f"{name} refused these credentials, so check you copied all of them."
            return f"{name} refused this key, so check you copied all of it."
        case CallFailure.INSTALL:
            return f"GAIA couldn't install {name}'s tools, so it couldn't check the {noun}. Try again shortly."
        case CallFailure.TIMEOUT:
            return f"{name} took too long to answer, so the {noun} isn't verified yet. Try again."
        case CallFailure.RUNNER:
            return "GAIA has no sandbox to run this connector in right now. Try again shortly."
        case CallFailure.EXIT:
            if kind is AuthKind.CLI_LOGIN:
                return "Signed in, but GAIA couldn't check the account. View terminal for details."
            return f"{name} didn't let GAIA check this {noun}. Make sure it can read."


def connect_error(
    connector_id: str, name: str, message: str, *, credential_refused: bool = False
) -> ConnectIntegrationResponse:
    """Answer a connect that failed with the copy the card shows."""
    return ConnectIntegrationResponse(
        status="error",
        integration_id=connector_id,
        name=name,
        error=message,
        credential_refused=credential_refused,
    )


async def connect_connector(
    user_id: str, connector_id: str, fields: Mapping[str, str] | None
) -> ConnectIntegrationResponse:
    """Verify the key method's fields in a throwaway runner; on success store them and the account."""
    try:
        doc, spec = await load_connector(user_id, connector_id)
    except ConnectorNotFoundError:
        return connect_error(connector_id, connector_id, f"Integration {connector_id} not found")
    if spec.key is None:
        return connect_error(connector_id, doc.name, f"{doc.name} connects by signing in")
    try:
        credential = KeyCredential(values=spec.key.values_from(fields or {}))
        return await verify_and_store(user_id, doc, spec, credential)
    except InvalidConnectorKeyError as e:
        log.set_ns("connector", id=connector_id, verify="refused_fields")
        return connect_error(connector_id, doc.name, str(e))


async def verify_and_store(
    user_id: str,
    doc: ResolvedIntegration,
    spec: ConnectorSpec,
    credential: ConnectorCredential,
    *,
    before_storing: Callable[[], Awaitable[None]] | None = None,
) -> ConnectIntegrationResponse:
    """Prove the credential with the verify call; on success store it, name the account and resume.

    before_storing runs under the connection's lock and may raise to keep nothing.
    """
    connector_id = doc.integration_id
    log.set_ns("connector", id=connector_id, action="connect", kind=spec.kind, auth=credential.kind)
    try:
        result = await run_with_credential(spec, spec.verify.args, credential, user_id=user_id)
    except ConnectorRunnerUnavailableError as e:
        log.set_ns("connector", verify="no_runner")
        log.warning(f"{LogTag.INTEGRATION} No sandbox to verify a connector", user_id=user_id)
        return connect_error(connector_id, doc.name, str(e))
    except ConnectorLimitError as e:
        log.set_ns("connector", verify="limited")
        return connect_error(connector_id, doc.name, str(e))
    if result.failure is not None:
        log.set_ns("connector", verify="failed", failure=result.failure)
        capture(
            UserId(user_id),
            IntegrationConnectorVerifyFailed(
                integration_id=connector_id,
                kind=spec.kind.value,
                auth=credential.kind.value,
                reason=result.failure.value,
            ),
        )
        return connect_error(
            connector_id,
            doc.name,
            failure_copy(
                doc.name,
                result.failure,
                credential.kind,
                len(credential.values)
                if isinstance(credential, KeyCredential)
                else 1,  # pragma: no mutate — only a key's copy reads the count
            ),
            credential_refused=result.failure is CallFailure.AUTH,
        )
    identity = extract_identity(spec.verify.identity, result.stdout) or _UNNAMED_ACCOUNT
    before = await user_integration_repository.get_for_user(user_id, connector_id)
    respecified = before is not None and not before.covers_connector(spec, shipped=is_shipped(spec))
    account_id = new_account_id()
    account = IntegrationAccount(
        id=account_id,
        # No provider hands out an account handle here, and handles are unique across users.
        connected_account_id=account_id,
        identity={"account": identity},
        label=identity,
    )
    # The lock a disconnect and a login write-back hold too: a connect never lands over either.
    async with MCPTokenStore(user_id).grant_lock(connector_id).hold():
        if before_storing is not None:
            await before_storing()
        await _record_connection(
            user_id, doc, spec, result.refreshed or credential, account, respecified=respecified
        )
    await invalidate_user_integration_caches(user_id)
    await publish_connected(
        IntegrationConnection(
            user_id=user_id,
            integration_id=connector_id,
            account=account,
            newly_connected=before is None or before.status != IntegrationStatus.CONNECTED,
            reconnected=before is not None and before.connected_at is not None,
            primary_live=True,
        )
    )
    capture(
        UserId(user_id),
        IntegrationConnected(
            integration_id=connector_id,
            managed_by=MANAGED_BY_CONNECTOR,
            connection_method=credential.kind.value,
        ),
    )
    log.set_ns("connector", verify="ok", status=IntegrationStatus.CONNECTED)
    log.info(f"{LogTag.INTEGRATION} Connector connected", connector_id=connector_id)
    return ConnectIntegrationResponse(
        status="connected",
        integration_id=connector_id,
        name=doc.name,
        message=f"Connected as {identity}",
        account_label=identity,
    )


@unit_of_work
async def _record_connection(
    user_id: str,
    doc: ResolvedIntegration,
    spec: ConnectorSpec,
    credential: ConnectorCredential,
    account: IntegrationAccount,
    *,
    respecified: bool,
) -> None:
    """Store the credential, the approved spec, the account and (for its owner) the verification together."""
    if respecified:
        # An "always allow" was for the connector as it was: the same command may do more now.
        await user_repository.drop_hil_allows(user_id, connector_key_prefix(doc.integration_id))
    await ConnectorCredentialStore(user_id).store(doc.integration_id, credential)
    await user_integration_repository.set_approved_connector(
        user_id,
        doc.integration_id,
        ApprovedConnector(
            name=doc.name,
            description=doc.description,
            icon_url=doc.icon_url,
            publisher_id=doc.created_by,
            spec=spec,
        ),
    )
    await save_accounts(user_id, doc.integration_id, [account], account.id)
    # Only the owner's credential vouches for the spec they would publish, and only as it was verified.
    if doc.created_by == user_id and await _still_stored(doc.integration_id, spec):
        await integration_repository.update(
            doc.integration_id, IntegrationUpdate(connector_verified_at=datetime.now(UTC))
        )


async def _still_stored(integration_id: str, spec: ConnectorSpec) -> bool:
    """Say whether the owner's connector still is spec: they may have redefined it while it was verified."""
    stored = await integration_repository.get_custom(integration_id)
    return (
        stored is not None
        and stored.connector_config is not None
        and stored.connector_config.trust_fingerprint() == spec.trust_fingerprint()
    )


async def disconnect_connector(user_id: str, connector_id: str, *, remove: bool) -> None:
    """Forget the user's credential and the account it named; remove also takes it off their list."""
    # Held past the commit: a login write-back between the two would restore the credential.
    async with MCPTokenStore(user_id).grant_lock(connector_id).hold():
        await _forget_connection(user_id, connector_id, remove=remove)
    await forget_login(user_id, connector_id)
    log.set_ns("connector", id=connector_id, action="disconnect")


@unit_of_work
async def _forget_connection(user_id: str, connector_id: str, *, remove: bool) -> None:
    """Delete the credential and the account or record it belongs to, in one transaction."""
    await mcp_credentials_repository.delete_for_integration(user_id, connector_id)
    await user_repository.drop_hil_allows(user_id, connector_key_prefix(connector_id))
    if remove:
        await remove_user_integration(user_id, connector_id)
        await integration_repository.delete_abandoned(connector_id)
        return
    await save_accounts(user_id, connector_id, [], None)
    await update_user_integration_status(user_id, connector_id, IntegrationStatus.CREATED)
