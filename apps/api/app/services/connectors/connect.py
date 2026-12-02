"""Connect a connector: prove the user's credential with the spec's verify call, then store it."""

from collections.abc import Mapping
from datetime import UTC, datetime
import json

import regex

from app.constants.connectors import MANAGED_BY_CONNECTOR
from app.constants.integrations import IntegrationStatus
from app.constants.log_tags import LogTag
from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import user_integration_repository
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
from app.services.connectors.limits import ConnectorLimitError
from app.services.connectors.selection import ConnectorRunnerUnavailableError
from app.services.connectors.service import (
    CallFailure,
    ConnectorNotFoundError,
    load_connector,
    run_with_credential,
)
from app.services.integrations.integration_accounts import save_accounts
from app.services.integrations.integration_resolver import ResolvedIntegration
from app.services.integrations.user_integration_status import publish_connected
from app.services.integrations.user_integrations import invalidate_user_integration_caches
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
_NUMBER = regex.compile(r"[-+]?[\d.,]+")
# The pattern comes from a spec anyone may write: a backtracking one must not hold the worker.
_IDENTITY_REGEX_TIMEOUT_SECONDS = 0.1
# What the copy calls the credential, by how the user connected.
_CREDENTIAL_NOUN = {AuthKind.KEY: "key", AuthKind.CLI_LOGIN: "sign-in"}


def _account_label(value: object) -> str | None:
    """Keep a value that can name an account: text, never a number such as a balance or a count."""
    if not isinstance(value, str) or _NUMBER.fullmatch(value.strip()):
        return None
    return value[:_IDENTITY_MAX_CHARS]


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
        return _account_label(value)
    if extractor.regex:
        try:
            match = regex.search(extractor.regex, stdout, timeout=_IDENTITY_REGEX_TIMEOUT_SECONDS)
        except TimeoutError:
            log.warning(f"{LogTag.INTEGRATION} Connector identity regex timed out")
            return None
        return _account_label(match.group(1)) if match else None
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


def connect_error(connector_id: str, name: str, message: str) -> ConnectIntegrationResponse:
    """Answer a connect that failed with the copy the card shows."""
    return ConnectIntegrationResponse(
        status="error", integration_id=connector_id, name=name, error=message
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
        return connect_error(connector_id, doc.name, str(e))


async def verify_and_store(
    user_id: str, doc: ResolvedIntegration, spec: ConnectorSpec, credential: ConnectorCredential
) -> ConnectIntegrationResponse:
    """Prove the credential with the verify call; on success store it, name the account and resume."""
    connector_id = doc.integration_id
    log.set_ns("connector", id=connector_id, action="connect", kind=spec.kind, auth=credential.kind)
    try:
        result = await run_with_credential(spec, spec.verify.args, credential, user_id=user_id)
    except ConnectorRunnerUnavailableError as e:
        log.warning(f"{LogTag.INTEGRATION} No sandbox to verify a connector", user_id=user_id)
        return connect_error(connector_id, doc.name, str(e))
    except ConnectorLimitError as e:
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
        )
    identity = extract_identity(spec.verify.identity, result.stdout) or _UNNAMED_ACCOUNT
    # The lock a disconnect and a login write-back hold too: a connect never lands over either.
    async with MCPTokenStore(user_id).grant_lock(connector_id).hold():
        await ConnectorCredentialStore(user_id).store(connector_id, result.refreshed or credential)
    try:
        # Before the connect lands: a crash between the two leaves an approval with no connection.
        await user_integration_repository.set_approved_connector(
            user_id,
            connector_id,
            ApprovedConnector(
                name=doc.name,
                description=doc.description,
                icon_url=doc.icon_url,
                publisher_id=doc.created_by,
                spec=spec,
            ),
        )
        account = IntegrationAccount(
            id=new_account_id(),
            connected_account_id=connector_id,
            identity={"account": identity},
            label=identity,
        )
        await save_accounts(user_id, connector_id, [account], account.id)
    except Exception:
        # A credential with no approval or account would read as a connection that never finished.
        await MCPTokenStore(user_id).delete_credentials(connector_id)
        raise
    # Only the owner's credential vouches for the spec they would publish.
    if doc.created_by == user_id:
        await integration_repository.update(
            connector_id, IntegrationUpdate(connector_verified_at=datetime.now(UTC))
        )
    await invalidate_user_integration_caches(user_id)
    await publish_connected(user_id, connector_id)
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


async def disconnect_connector(user_id: str, connector_id: str) -> None:
    """Forget the user's credential and the account it named; the connector stays to reconnect or delete."""
    await MCPTokenStore(user_id).delete_credentials(connector_id)
    await save_accounts(user_id, connector_id, [], None)
    log.set_ns("connector", id=connector_id, action="disconnect")
