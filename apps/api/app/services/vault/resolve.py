"""Open a vault item at its point of use, server-side, after its consent and site are checked again.

The only reader of item values. Every open is audited with the use, the place and the run.
"""

from dataclasses import dataclass, field

from app.constants.log_tags import LogTag
from app.constants.vault import VaultUseKind
from app.models.vault_db_models import VaultItem, VaultItemKind
from app.services.analytics_service import capture
from app.services.mcp.credential_cipher import CredentialPurpose, VaultCell, VaultField
from app.services.mcp.credential_vault import audited_open
from app.services.vault.consent import (
    VaultUse,
    VaultUseRefusedError,
    has_consent,
    scope_for,
)
from app.services.vault.items import find_item, touch_used
from shared.py.analytics import UserId
from shared.py.analytics.catalog.vault import VaultSecretUsed
from shared.py.wide_events import log


@dataclass(frozen=True)
class ResolvedItem:
    """An item's values for one use, held in memory only by the code that types or injects them."""

    item_id: str
    name: str
    kind: VaultItemKind
    #: The host it may be typed on; None for a note, typed on any https page.
    site: str | None
    secret: str = field(repr=False)
    username: str | None = field(default=None, repr=False)
    totp_seed: str | None = field(default=None, repr=False)


async def _open(
    item: VaultItem, vault_field: VaultField, stored: str | None, **context: str
) -> str | None:
    if stored is None:
        return None
    cell = VaultCell(item.user_id, item.id, vault_field)
    return await audited_open(cell, stored, CredentialPurpose.RUN, **context)


async def resolve_use(user_id: str, use: VaultUse, run_id: str) -> ResolvedItem:
    """Return the item's values for this use; raise VaultUseRefusedError when it is not allowed now."""
    item = await find_item(user_id, use.item_ref)
    if item is None:
        raise VaultUseRefusedError(f"No vault item is named '{use.item_ref}'.")
    scope = scope_for(item, use)
    if not await has_consent(item, scope):
        raise VaultUseRefusedError(
            f"The user has not approved '{item.name}' {_place(use)}; ask again to get their approval."
        )
    context = {"use": use.use.value, "scope": scope, "run_id": run_id}
    secret = await _open(item, VaultField.SECRET, item.secret, **context)
    if secret is None:  # pragma: no cover — secret is NOT NULL
        raise VaultUseRefusedError(f"'{item.name}' holds no secret.")
    resolved = ResolvedItem(
        item_id=item.id,
        name=item.name,
        kind=item.kind,
        site=scope
        if item.kind is not VaultItemKind.NOTE and use.use is VaultUseKind.BROWSER
        else None,
        secret=secret,
        username=await _open(item, VaultField.USERNAME, item.username, **context),
        totp_seed=await _open(item, VaultField.TOTP_SEED, item.totp_seed, **context),
    )
    await touch_used(item.id)
    capture(UserId(user_id), VaultSecretUsed(kind=item.kind.value, use=use.use.value))
    log.info(f"{LogTag.VAULT} Vault item used", vault={"item_id": item.id, "use": use.use.value})
    return resolved


def _place(use: VaultUse) -> str:
    return "in the sandbox" if use.use is VaultUseKind.SANDBOX else f"on {use.site}"
