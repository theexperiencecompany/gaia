"""Show a secret request and save what the user entered, through the path the target's own card uses.

One request names its target (a vault item, a key connector's key, an MCP server's token),
and its fields come from that target's own spec. The link is single-use and short-lived and
only opens under the owner's web session; a save runs the same path the target's own card does.
"""

from collections.abc import Mapping
import uuid

from pydantic import SecretStr

from app.constants.log_tags import LogTag
from app.constants.vault import SecretRequestKind
from app.constants.waits import WaitCondition
from app.db.repositories.secret_requests import secret_request_repository
from app.models.connector_auth import CredentialField, FieldInput
from app.models.secret_request_models import SecretRequest
from app.models.vault_db_models import VaultItemKind
from app.schemas.vault import (
    ConnectorKeyTarget,
    CreateVaultItemRequest,
    McpTokenTarget,
    SecretRequestPreview,
    SecretRequestSaved,
    UpdateVaultItemRequest,
    VaultItemTarget,
)
from app.services.analytics_service import capture
from app.services.connectors.chat_notice import log_notice
from app.services.connectors.service import ConnectorNotFoundError, load_connector
from app.services.integrations.integration_connection_service import (
    initiate_integration_connection,
)
from app.services.integrations.integration_resolver import IntegrationResolver
from app.services.vault.items import (
    VaultItemInvalidError,
    VaultItemNotFoundError,
    create_item,
    find_item,
    update_item,
)
from app.services.vault.request_links import SecretRequestNotFoundError
from app.services.wait_service import report_wait_met
from shared.py.analytics import UserId
from shared.py.analytics.catalog.vault import VaultItemSaved
from shared.py.wide_events import log

USERNAME_FIELD = "username"
SECRET_FIELD = "secret"  # nosec B105 -- a field name
TOTP_FIELD = "totp_seed"
TOKEN_FIELD = "token"  # nosec B105 -- a field name

_ITEM_SECRET_LABEL = {
    VaultItemKind.LOGIN: "Password",
    VaultItemKind.API_KEY: "API key",
    VaultItemKind.NOTE: "Note",
}


def _item_fields(target: VaultItemTarget) -> list[CredentialField]:
    fields: list[CredentialField] = []
    if target.item_kind is VaultItemKind.LOGIN:
        fields.append(
            CredentialField(name=USERNAME_FIELD, label="Username or email", input=FieldInput.TEXT)
        )
    fields.append(
        CredentialField(
            name=SECRET_FIELD,
            label=_ITEM_SECRET_LABEL[target.item_kind],
            input=FieldInput.FILE if target.item_kind is VaultItemKind.NOTE else FieldInput.SECRET,
        )
    )
    if target.with_totp:
        fields.append(
            CredentialField(
                name=TOTP_FIELD, label="2FA setup key", placeholder="JBSW Y3DP EHPK 3PXP"
            )
        )
    return fields


async def preview(request: SecretRequest) -> SecretRequestPreview:
    """Describe a request for its page or card: the title, the one-line purpose, where, and its fields."""
    target = request.target
    if isinstance(target, VaultItemTarget):
        return SecretRequestPreview(
            request_id=request.id,
            kind=SecretRequestKind.VAULT_ITEM,
            title=f"Add {target.name} to your vault",
            purpose=request.reason,
            site=target.hosts[0] if target.hosts else None,
            icon_url=None,
            fields=_item_fields(target),
            expires_at=request.expires_at,
        )
    if isinstance(target, ConnectorKeyTarget):
        doc, spec = await load_connector(request.user_id, target.integration_id)
        if spec.key is None:
            raise SecretRequestNotFoundError(target.integration_id)
        return SecretRequestPreview(
            request_id=request.id,
            kind=SecretRequestKind.CONNECTOR_KEY,
            title=f"Connect {doc.name}",
            purpose=request.reason,
            site=spec.provider_domain,
            icon_url=doc.icon_url,
            fields=list(spec.key.fields),
            expires_at=request.expires_at,
        )
    resolved = await IntegrationResolver.resolve_for_user(target.integration_id, request.user_id)
    if resolved is None:
        raise SecretRequestNotFoundError(target.integration_id)
    return SecretRequestPreview(
        request_id=request.id,
        kind=SecretRequestKind.MCP_TOKEN,
        title=f"Connect {resolved.name}",
        purpose=request.reason,
        site=None,
        icon_url=resolved.icon_url,
        fields=[CredentialField(name=TOKEN_FIELD, label="API token")],
        expires_at=request.expires_at,
    )


async def submit(request: SecretRequest, values: Mapping[str, SecretStr]) -> SecretRequestSaved:
    """Save what the user entered through the target's own path; a refusal keeps the request for a retry."""
    target = request.target
    if isinstance(target, VaultItemTarget):
        saved = await _save_item(request, target, values)
    else:
        saved = await _connect(request, target, values)
    if saved.status == "saved":
        await secret_request_repository.delete(request.id)
        log.info(f"{LogTag.VAULT} Secret request saved", vault={"kind": target.kind})
    elif request.by_link and request.conversation_id:
        await log_notice(
            request.conversation_id,
            request.user_id,
            f"secret-request-refused:{request.id}:{uuid.uuid4().hex}",
            f"That didn't work: {saved.error} Try again on the same link.",
        )
    return saved


def _plain(values: Mapping[str, SecretStr], name: str) -> str | None:
    value = values.get(name)
    return value.get_secret_value() if value is not None else None


async def _save_item(
    request: SecretRequest, target: VaultItemTarget, values: Mapping[str, SecretStr]
) -> SecretRequestSaved:
    secret = _plain(values, SECRET_FIELD)
    if not secret or not secret.strip():
        return SecretRequestSaved(
            status="error", error=f"Enter the {_ITEM_SECRET_LABEL[target.item_kind].lower()}."
        )
    totp = _plain(values, TOTP_FIELD)
    username = _plain(values, USERNAME_FIELD)
    existing = await find_item(request.user_id, target.replaces_item_id or target.name)
    try:
        if existing is not None and existing.kind is target.item_kind:
            item = await update_item(
                request.user_id,
                existing.id,
                UpdateVaultItemRequest(
                    secret=SecretStr(secret),
                    username=username,
                    totp_seed=SecretStr(totp) if totp else None,
                    hosts=sorted(set(existing.hosts) | set(target.hosts)),
                ),
            )
        else:
            item = await create_item(
                request.user_id,
                CreateVaultItemRequest(
                    name=target.name,
                    kind=target.item_kind,
                    hosts=target.hosts,
                    username=username,
                    secret=SecretStr(secret),
                    totp_seed=SecretStr(totp) if totp else None,
                ),
            )
    except (VaultItemInvalidError, VaultItemNotFoundError) as e:
        return SecretRequestSaved(status="error", error=str(e))
    capture(
        UserId(request.user_id),
        VaultItemSaved(
            kind=target.item_kind.value, via="secret_request", replaced=existing is not None
        ),
    )
    await report_wait_met(request.user_id, WaitCondition.SECRET_SAVED, request.id)
    return SecretRequestSaved(status="saved", item_id=item.id)


async def _connect(
    request: SecretRequest,
    target: ConnectorKeyTarget | McpTokenTarget,
    values: Mapping[str, SecretStr],
) -> SecretRequestSaved:
    """Connect through the connect route's own path: a key verifies and stores, a token stores; both resume."""
    resolved = await IntegrationResolver.resolve_for_user(target.integration_id, request.user_id)
    if resolved is None:
        return SecretRequestSaved(status="error", error="This integration is no longer available.")
    plain = {name: value.get_secret_value() for name, value in values.items()}
    try:
        result = await initiate_integration_connection(
            request.user_id,
            resolved,
            bearer_token=plain.get(TOKEN_FIELD) if isinstance(target, McpTokenTarget) else None,
            connector_fields=plain if isinstance(target, ConnectorKeyTarget) else None,
        )
    except ConnectorNotFoundError:
        return SecretRequestSaved(status="error", error="This integration is no longer available.")
    if result.status == "error":
        return SecretRequestSaved(status="error", error=result.error or "That didn't connect.")
    return SecretRequestSaved(status="saved")
