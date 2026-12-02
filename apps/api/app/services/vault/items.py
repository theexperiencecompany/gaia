"""A user's vault items: create, replace, rename, delete and list, every value sealed and none returned."""

from collections.abc import Sequence
from datetime import UTC, datetime
import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.log_tags import LogTag
from app.constants.vault import VAULT_MAX_ITEMS_PER_USER, VaultItemKind
from app.db.postgresql import get_db_session
from app.models.vault_db_models import VaultGrant, VaultItem
from app.schemas.vault import (
    CreateVaultItemRequest,
    UpdateVaultItemRequest,
    VaultGrantResponse,
    VaultItemResponse,
    VaultItemValues,
)
from app.services.analytics_service import capture
from app.services.envelope.cipher import VaultCell, VaultField
from app.services.envelope.sealing import seal
from app.services.vault.kinds import VAULT_KIND_RULES, SiteRule
from shared.py.analytics import UserId
from shared.py.analytics.catalog.vault import VaultItemSaved, VaultSaveVia
from shared.py.wide_events import log

_BASE32 = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567=")


class VaultItemInvalidError(ValueError):
    """An item breaks a vault rule; the message is the user's copy."""


class VaultItemNotFoundError(LookupError):
    """No item of this user has that id or name."""


def check_shape(
    kind: VaultItemKind, hosts: Sequence[str], has_username: bool, has_totp: bool
) -> None:
    """Raise VaultItemInvalidError when an item's parts break its kind's rules."""
    rules = VAULT_KIND_RULES[kind]
    if (
        (rules.site is SiteRule.REQUIRED and not hosts)
        or (rules.site is SiteRule.NONE and bool(hosts))
        or (has_username and not rules.has_username)
        or (has_totp and not rules.has_totp)
    ):
        raise VaultItemInvalidError(rules.misfit)


def to_response(item: VaultItem, grants: Sequence[VaultGrant]) -> VaultItemResponse:
    return VaultItemResponse(
        id=item.id,
        name=item.name,
        kind=item.kind,
        hosts=list(item.hosts),
        has_username=item.username is not None,
        has_totp=item.totp_seed is not None,
        include_subdomains=item.include_subdomains,
        created_at=item.created_at,
        secret_updated_at=item.secret_updated_at,
        last_used_at=item.last_used_at,
        grants=[
            VaultGrantResponse(id=grant.id, host=grant.scope, granted_at=grant.granted_at)
            for grant in grants
            if grant.expires_at is None
        ],
    )


async def _seal_values(item: VaultItem, values: VaultItemValues) -> None:
    """Seal every value the request carries into its own cell of the item; leave the rest."""

    async def sealed(field: VaultField, plaintext: str) -> str:
        return await seal(VaultCell(item.user_id, item.id, field), plaintext)

    if values.username is not None:
        item.username = (
            await sealed(VaultField.USERNAME, values.username) if values.username else None
        )
    if values.secret is not None:
        item.secret = await sealed(VaultField.SECRET, values.secret.get_secret_value())
        item.secret_updated_at = datetime.now(UTC)
    if values.totp_seed is not None:
        item.totp_seed = await sealed(
            VaultField.TOTP_SEED, _totp_seed(values.totp_seed.get_secret_value())
        )


def _totp_seed(written: str) -> str:
    """Return a TOTP seed as base32 without spaces; raise VaultItemInvalidError when it is not one."""
    seed = written.replace(" ", "").upper()
    if not seed or any(char not in _BASE32 for char in seed):
        raise VaultItemInvalidError(
            "The 2FA setup key should be the letters and digits the site shows."
        )
    return seed


async def _grants(session: AsyncSession, item_ids: Sequence[str]) -> dict[str, list[VaultGrant]]:
    rows = (
        await session.execute(select(VaultGrant).where(VaultGrant.item_id.in_(item_ids)))
    ).scalars()
    by_item: dict[str, list[VaultGrant]] = {item_id: [] for item_id in item_ids}
    for grant in rows:
        by_item[grant.item_id].append(grant)
    return by_item


def capture_item_saved(
    user_id: str, item: VaultItemResponse, *, via: VaultSaveVia, replaced: bool
) -> None:
    """Count a save that went through: a new item, or new values for one the user had."""
    capture(UserId(user_id), VaultItemSaved(kind=item.kind.value, via=via, replaced=replaced))


async def create_item(user_id: str, request: CreateVaultItemRequest) -> VaultItemResponse:
    """Save a new item; a name the user already has is refused."""
    check_shape(request.kind, request.hosts, bool(request.username), request.totp_seed is not None)
    item = VaultItem(
        id=uuid.uuid4().hex,
        user_id=user_id,
        name=request.name.strip(),
        kind=request.kind,
        hosts=sorted(set(request.hosts)),
        include_subdomains=request.include_subdomains,
    )
    await _seal_values(item, request)
    async with get_db_session() as session:
        count = (
            await session.execute(
                select(func.count()).select_from(VaultItem).where(VaultItem.user_id == user_id)
            )
        ).scalar_one()
        if count >= VAULT_MAX_ITEMS_PER_USER:
            raise VaultItemInvalidError(
                f"The vault holds at most {VAULT_MAX_ITEMS_PER_USER} items."
            )
        session.add(item)
        try:
            await session.commit()
        except IntegrityError:
            raise VaultItemInvalidError(f"You already have an item named {item.name}.") from None
        await session.refresh(item)
    log.info(f"{LogTag.VAULT} Saved a vault item", vault={"item_id": item.id, "kind": item.kind})
    return to_response(item, [])


async def update_item(
    user_id: str, item_id: str, request: UpdateVaultItemRequest
) -> VaultItemResponse:
    """Rename, re-host or replace values of an item; a host taken off it loses its grant."""
    async with get_db_session() as session:
        item = await _owned(session, user_id, item_id)
        hosts = sorted(set(request.hosts)) if request.hosts is not None else list(item.hosts)
        has_username = (
            bool(request.username) if request.username is not None else item.username is not None
        )
        has_totp = request.totp_seed is not None or item.totp_seed is not None
        check_shape(item.kind, hosts, has_username, has_totp)
        if request.name is not None:
            item.name = request.name.strip()
        removed = set(item.hosts) - set(hosts)
        item.hosts = hosts
        if request.include_subdomains is not None:
            item.include_subdomains = request.include_subdomains
        await _seal_values(item, request)
        if removed:
            await session.execute(
                delete(VaultGrant).where(
                    VaultGrant.item_id == item.id, VaultGrant.scope.in_(removed)
                )
            )
        try:
            await session.commit()
        except IntegrityError:
            raise VaultItemInvalidError(f"You already have an item named {item.name}.") from None
        await session.refresh(item)
        grants = (await _grants(session, [item.id]))[item.id]
    log.info(f"{LogTag.VAULT} Changed a vault item", vault={"item_id": item.id})
    return to_response(item, grants)


async def delete_item(user_id: str, item_id: str) -> VaultItemKind:
    """Delete an item and its grants; return its kind."""
    async with get_db_session() as session:
        item = await _owned(session, user_id, item_id)
        kind = item.kind
        await session.delete(item)
        await session.commit()
    log.info(f"{LogTag.VAULT} Deleted a vault item", vault={"item_id": item_id})
    return kind


async def list_items(user_id: str) -> list[VaultItemResponse]:
    async with get_db_session() as session:
        items = (
            (
                await session.execute(
                    select(VaultItem).where(VaultItem.user_id == user_id).order_by(VaultItem.name)
                )
            )
            .scalars()
            .all()
        )
        grants = await _grants(session, [item.id for item in items])
    return [to_response(item, grants[item.id]) for item in items]


async def find_item(user_id: str, ref: str) -> VaultItem | None:
    """Return the user's item by id, or else by name, case-insensitively."""
    async with get_db_session() as session:
        by_id = await session.get(VaultItem, ref)
        if by_id is not None and by_id.user_id == user_id:
            return by_id
        return (
            await session.execute(
                select(VaultItem).where(
                    VaultItem.user_id == user_id, func.lower(VaultItem.name) == ref.strip().lower()
                )
            )
        ).scalar_one_or_none()


async def _owned(session: AsyncSession, user_id: str, item_id: str) -> VaultItem:
    item = await session.get(VaultItem, item_id)
    if item is None or item.user_id != user_id:
        raise VaultItemNotFoundError(item_id)
    return item


async def touch_used(item_id: str) -> None:
    async with get_db_session() as session:
        item = await session.get(VaultItem, item_id)
        if item is not None:
            item.last_used_at = datetime.now(UTC)
            await session.commit()
