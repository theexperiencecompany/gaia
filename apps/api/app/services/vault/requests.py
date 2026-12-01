"""Show a secret request and save what the user entered, through the path the target's own card uses.

One request names its target (a vault item, a key connector's key, an MCP server's token),
and its fields come from that target's own spec. Replacing a saved item's value never moves
where it is used: a host the request would add is shown, and added only when the user confirms.
"""

from collections.abc import Mapping
import uuid

from pydantic import SecretStr

from app.constants.log_tags import LogTag
from app.constants.vault import SecretRequestKind, SecretRequestOutcome
from app.constants.waits import WaitCondition
from app.db.repositories.secret_requests import secret_request_repository
from app.models.connector_auth import CredentialField
from app.models.secret_request_models import SecretRequest
from app.models.vault_db_models import VaultItem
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
from app.services.envelope.cipher import VaultField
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
from app.services.vault.kinds import VAULT_KIND_RULES, value_fields
from app.services.vault.request_links import SecretRequestNotFoundError
from app.services.wait_service import report_wait_met
from shared.py.analytics import UserId
from shared.py.analytics.catalog.vault import VaultItemSaved
from shared.py.wide_events import log

TOKEN_FIELD = "token"  # nosec B105 -- a field name


def _item_fields(target: VaultItemTarget) -> list[CredentialField]:
    return [form.field for form in value_fields(target.item_kind, with_totp=target.with_totp)]


async def _replaced(request: SecretRequest, target: VaultItemTarget) -> VaultItem | None:
    """Return the saved item a vault-item request replaces: the one it names, of the same kind."""
    existing = await find_item(request.user_id, target.replaces_item_id or target.name)
    return existing if existing is not None and existing.kind is target.item_kind else None


def _new_hosts(target: VaultItemTarget, existing: VaultItem | None) -> list[str]:
    return sorted(set(target.hosts) - set(existing.hosts)) if existing is not None else []


async def preview(request: SecretRequest) -> SecretRequestPreview:
    """Describe a request for its page or card: the title, the one-line purpose, where, and its fields."""
    target = request.target
    if isinstance(target, VaultItemTarget):
        existing = await _replaced(request, target)
        return SecretRequestPreview(
            request_id=request.id,
            kind=SecretRequestKind.VAULT_ITEM,
            title=f"{'Replace' if existing else 'Add'} {target.name} {'in' if existing else 'to'} your vault",
            purpose=request.reason,
            site=target.hosts[0] if target.hosts else None,
            icon_url=None,
            fields=_item_fields(target),
            new_hosts=_new_hosts(target, existing),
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


async def submit(
    request: SecretRequest, values: Mapping[str, SecretStr], *, add_hosts: bool
) -> SecretRequestSaved:
    """Save what the user entered through the target's own path; a refusal keeps the request for a retry.

    add_hosts is the user's confirmation, on the page, of every host the preview said it would add.
    """
    target = request.target
    if isinstance(target, VaultItemTarget):
        saved = await _save_item(request, target, values, add_hosts=add_hosts)
    else:
        saved = await _connect(request, target, values)
    if saved.status is SecretRequestOutcome.SAVED:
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
    request: SecretRequest,
    target: VaultItemTarget,
    values: Mapping[str, SecretStr],
    *,
    add_hosts: bool,
) -> SecretRequestSaved:
    secret = _plain(values, VaultField.SECRET)
    if not secret or not secret.strip():
        value_label = VAULT_KIND_RULES[target.item_kind].value_label
        return SecretRequestSaved(
            status=SecretRequestOutcome.ERROR, error=f"Enter the {value_label.lower()}."
        )
    totp = _plain(values, VaultField.TOTP_SEED)
    username = _plain(values, VaultField.USERNAME)
    existing = await _replaced(request, target)
    try:
        if existing is not None:
            added = _new_hosts(target, existing) if add_hosts else []
            item = await update_item(
                request.user_id,
                existing.id,
                UpdateVaultItemRequest(
                    secret=SecretStr(secret),
                    username=username,
                    totp_seed=SecretStr(totp) if totp else None,
                    hosts=[*existing.hosts, *added] if added else None,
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
        return SecretRequestSaved(status=SecretRequestOutcome.ERROR, error=str(e))
    capture(
        UserId(request.user_id),
        VaultItemSaved(
            kind=target.item_kind.value, via="secret_request", replaced=existing is not None
        ),
    )
    await report_wait_met(request.user_id, WaitCondition.SECRET_SAVED, request.id)
    return SecretRequestSaved(status=SecretRequestOutcome.SAVED, item_id=item.id)


async def _connect(
    request: SecretRequest,
    target: ConnectorKeyTarget | McpTokenTarget,
    values: Mapping[str, SecretStr],
) -> SecretRequestSaved:
    """Connect through the connect route's own path: a key verifies and stores, a token stores; both resume."""
    resolved = await IntegrationResolver.resolve_for_user(target.integration_id, request.user_id)
    if resolved is None:
        return SecretRequestSaved(
            status=SecretRequestOutcome.ERROR, error="This integration is no longer available."
        )
    plain = {name: value.get_secret_value() for name, value in values.items()}
    try:
        result = await initiate_integration_connection(
            request.user_id,
            resolved,
            bearer_token=plain.get(TOKEN_FIELD) if isinstance(target, McpTokenTarget) else None,
            connector_fields=plain if isinstance(target, ConnectorKeyTarget) else None,
        )
    except ConnectorNotFoundError:
        return SecretRequestSaved(
            status=SecretRequestOutcome.ERROR, error="This integration is no longer available."
        )
    if result.status == "error":
        return SecretRequestSaved(
            status=SecretRequestOutcome.ERROR, error=result.error or "That didn't connect."
        )
    return SecretRequestSaved(status=SecretRequestOutcome.SAVED)
