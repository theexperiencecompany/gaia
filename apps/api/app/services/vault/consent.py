"""Where a tool call would use vault items, and the user's consent for each.

A login or site-bound key typed on its site asks once per site. Anything set in the code
sandbox, and any note, asks on every call: the approval covers that one call, so code the
model writes later never reuses it. Read by the gate (ask, record) and the resolver (refuse).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.constants.vault import (
    ONCE_GRANT_TTL_SECONDS,
    ONCE_SCOPE_PREFIX,
    VaultItemKind,
    VaultUseKind,
)
from app.db.postgresql import get_db_session
from app.models.hil_models import ApprovalDescription, ApprovalDetail
from app.models.vault_db_models import VaultGrant, VaultItem
from app.services.vault.items import find_item
from app.utils.sites import on_site, site_of

BROWSER_TASK_TOOL = "browser_task"
BASH_TOOL = "bash"
# Both tools name their vault uses in this argument: an alias or env var name to an item.
SECRETS_ARG = "secrets"


@dataclass(frozen=True)
class VaultUse:
    """One item a call names, and where it goes: typed on a site, or set in the sandbox."""

    item_ref: str
    use: VaultUseKind
    site: str | None = None


class _NamedBrowserUse(BaseModel):
    """A browser task's vault use as its call names it, before the tool checks it."""

    item: str = ""
    site: str | None = None


@dataclass(frozen=True)
class Consent:
    """The consent one use needs: its item, and the scope a grant must name."""

    item_id: str
    item_name: str
    kind: VaultItemKind
    scope: str
    use: VaultUseKind

    @property
    def is_once(self) -> bool:
        return self.scope.startswith(ONCE_SCOPE_PREFIX)

    def place(self) -> str:
        """Say where the item will be used, for an approval card."""
        if self.use is VaultUseKind.SANDBOX:
            return "in this command only"
        return "for this task only" if self.is_once else f"on {self.scope}"


class VaultUseRefusedError(ValueError):
    """A use the vault never allows (another site, a login in the sandbox); the message tells the model."""


def vault_uses(tool_name: str, args: Mapping[str, object]) -> list[VaultUse]:
    """Read the vault uses a call's arguments name; a call of any other tool names none."""
    named = args.get(SECRETS_ARG)
    if not isinstance(named, Mapping):
        return []
    if tool_name == BROWSER_TASK_TOOL:
        return [
            _browser_use(_NamedBrowserUse.model_validate(use))
            for use in named.values()
            if isinstance(use, Mapping)
        ]
    if tool_name == BASH_TOOL:
        return [VaultUse(item_ref=str(ref), use=VaultUseKind.SANDBOX) for ref in named.values()]
    return []


def _browser_use(named: _NamedBrowserUse) -> VaultUse:
    site = site_of(named.site) if named.site is not None else None
    return VaultUse(item_ref=named.item, use=VaultUseKind.BROWSER, site=site)


def scope_for(item: VaultItem, use: VaultUse) -> str:
    """Return the grant scope a use needs; raise VaultUseRefusedError for a use never allowed."""
    if use.use is VaultUseKind.SANDBOX:
        if item.kind is VaultItemKind.LOGIN:
            raise VaultUseRefusedError(
                f"'{item.name}' is a login: it is only typed into its own site, never set in the sandbox."
            )
        if item.hosts:
            raise VaultUseRefusedError(
                f"'{item.name}' is bound to {', '.join(item.hosts)}, so it is only typed on those "
                "sites; the sandbox cannot be held to a host."
            )
        return ONCE_SCOPE_PREFIX
    if item.kind is VaultItemKind.NOTE:
        return ONCE_SCOPE_PREFIX
    if not item.hosts:
        raise VaultUseRefusedError(
            f"'{item.name}' has no site, so it is never typed into a page; use it in bash instead."
        )
    host = next(
        (
            h
            for h in item.hosts
            if use.site and on_site(use.site, h, subdomains=item.include_subdomains)
        ),
        None,
    )
    if host is None:
        raise VaultUseRefusedError(
            f"'{item.name}' is used only on {', '.join(item.hosts)}, not {use.site or 'no site'}."
        )
    return host


async def first_refusal(user_id: str, uses: list[VaultUse]) -> str | None:
    """Say why the first use that can never go ahead cannot (no such item, wrong place); None when all can."""
    for use in uses:
        item = await find_item(user_id, use.item_ref)
        if item is None:
            return (
                f"no vault item is named '{use.item_ref}'. Check list_vault_items, or ask the "
                "user to save it with request_secret."
            )
        try:
            scope_for(item, use)
        except VaultUseRefusedError as e:
            return str(e)
    return None


async def _has_grant(item_id: str, scope: str) -> bool:
    async with get_db_session() as session:
        grant = (
            await session.execute(
                select(VaultGrant.id).where(
                    VaultGrant.item_id == item_id, VaultGrant.scope == scope
                )
            )
        ).first()
    return grant is not None


async def missing_consents(
    user_id: str, tool_name: str, args: Mapping[str, object]
) -> list[Consent]:
    """Return the consents a call needs and has not got; a use that names no item or is refused needs none.

    Those uses are refused by the tool itself, with a reason the model can act on.
    """
    missing: list[Consent] = []
    for use in vault_uses(tool_name, args):
        item = await find_item(user_id, use.item_ref)
        if item is None:
            continue
        try:
            scope = scope_for(item, use)
        except VaultUseRefusedError:
            continue
        if scope == ONCE_SCOPE_PREFIX or not await _has_grant(item.id, scope):
            missing.append(Consent(item.id, item.name, item.kind, scope, use.use))
    return missing


def with_consents(description: ApprovalDescription, consents: list[Consent]) -> ApprovalDescription:
    """Add to an approval card the vault items the call would use, and where, for the first time."""
    details = [
        ApprovalDetail(label="Uses your saved", value=f"{consent.item_name} {consent.place()}")
        for consent in consents
    ]
    return description.model_copy(
        update={"details": [*description.details, *details], "covers_call": False}
    )


async def record_consents(
    user_id: str, tool_name: str, args: Mapping[str, object], approval_id: str
) -> None:
    """Grant what an approved call needed: a standing grant per site, else one spent only by this approval."""
    expires = datetime.now(UTC) + timedelta(seconds=ONCE_GRANT_TTL_SECONDS)
    for consent in await missing_consents(user_id, tool_name, args):
        once = consent.scope == ONCE_SCOPE_PREFIX
        async with get_db_session() as session:
            await session.execute(
                insert(VaultGrant)
                .values(
                    user_id=user_id,
                    item_id=consent.item_id,
                    scope=f"{ONCE_SCOPE_PREFIX}{approval_id}" if once else consent.scope,
                    expires_at=expires if once else None,
                )
                .on_conflict_do_nothing(constraint="uq_vault_grants_item_scope")
            )
            await session.commit()


async def has_consent(item: VaultItem, scope: str, approval_id: str | None) -> bool:
    """Whether a use may go ahead now: a standing grant, or the one-shot grant of the approval it runs under, spent here."""
    if scope != ONCE_SCOPE_PREFIX:
        return await _has_grant(item.id, scope)
    if approval_id is None:
        return False
    async with get_db_session() as session:
        spent = await session.scalar(
            delete(VaultGrant)
            .where(
                VaultGrant.item_id == item.id,
                VaultGrant.scope == f"{ONCE_SCOPE_PREFIX}{approval_id}",
                VaultGrant.expires_at > datetime.now(UTC),
            )
            .returning(VaultGrant.id)
        )
        await session.commit()
    return spent is not None


async def revoke_grant(user_id: str, grant_id: int) -> VaultItemKind | None:
    """Revoke one standing grant of the user's and return its item's kind; None when they hold none."""
    async with get_db_session() as session:
        item_id = await session.scalar(
            delete(VaultGrant)
            .where(VaultGrant.id == grant_id, VaultGrant.user_id == user_id)
            .returning(VaultGrant.item_id)
        )
        item = await session.get(VaultItem, item_id) if item_id is not None else None
        kind = item.kind if item is not None else None
        await session.commit()
    return kind
