"""Each user's data key: made on first need, stored wrapped by the KEK, unwrapped into a short cache."""

from dataclasses import dataclass
from datetime import UTC, datetime

from cachetools import TTLCache
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.constants.log_tags import LogTag
from app.db.postgresql import get_db_session
from app.models.vault_db_models import UserDataKey
from app.services.envelope.cipher import INSTANCE_OWNER, DataKey
from app.services.envelope.kek import (
    DataKeyOwner,
    KekError,
    KeyEncryptionKey,
    current_kek,
    kek_for_wrapped,
)
from shared.py.wide_events import log

DATA_KEY_VERSION = 1
# beats a KMS round trip per decrypt; a re-wrap or an account deletion clears the user's entry
_CACHE_TTL_SECONDS = 60 * 60
_CACHE_MAX_USERS = 1024
_cache: TTLCache[str, DataKey] = TTLCache(maxsize=_CACHE_MAX_USERS, ttl=_CACHE_TTL_SECONDS)


def forget_cached(user_id: str | None = None) -> None:
    """Drop one user's unwrapped data key from this process, or every user's."""
    if user_id is None:
        _cache.clear()
    else:
        _cache.pop(user_id, None)


async def _unwrap(kek: KeyEncryptionKey, row: UserDataKey) -> DataKey:
    owner = DataKeyOwner(user_id=row.user_id, version=row.version)
    if row.kek != kek.name:
        raise KekError(
            f"{row.user_id}'s data key is wrapped by the {row.kek} KEK, but this deployment "
            f"wraps with {kek.name}: re-wrap it (scripts/vault_rewrap.py) before using it"
        )
    secret = await kek.unwrap(owner, row.wrapped)
    return DataKey(user_id=row.user_id, version=row.version, secret=secret)


async def data_key(user_id: str) -> DataKey:
    """Return the user's data key, making and storing a wrapped one the first time."""
    if (cached := _cache.get(user_id)) is not None:
        return cached
    kek = current_kek()
    async with get_db_session() as session:
        row = await session.get(UserDataKey, user_id)
        if row is None:
            _, wrapped = await kek.new_data_key(DataKeyOwner(user_id, DATA_KEY_VERSION))
            # Two first seals at once: one insert lands, both read back the one that did.
            await session.execute(
                insert(UserDataKey)
                .values(user_id=user_id, version=DATA_KEY_VERSION, wrapped=wrapped, kek=kek.name)
                .on_conflict_do_nothing(index_elements=[UserDataKey.user_id])
            )
            await session.commit()
            row = await session.get(UserDataKey, user_id, populate_existing=True)
            if row is None:
                raise KekError(f"{user_id}'s data key was not stored")
            log.info(f"{LogTag.VAULT} Made a user data key", kek=kek.name)
    key = await _unwrap(kek, row)
    _cache[user_id] = key
    return key


async def delete_data_key(user_id: str) -> None:
    """Delete the user's data key: every value sealed under it can never be opened again.

    Refuses the instance's own key, which no account owns.
    """
    if user_id == INSTANCE_OWNER:
        raise ValueError("the instance data key is not a user's: it is never deleted with one")
    async with get_db_session() as session:
        await session.execute(delete(UserDataKey).where(UserDataKey.user_id == user_id))
        await session.commit()
    forget_cached(user_id)


@dataclass(frozen=True)
class RewrapReport:
    """What a re-wrap did: how many keys moved, and the owners whose key no KEK here opens."""

    moved: int
    unreadable: tuple[str, ...]


async def rewrap_all(target: KeyEncryptionKey, apply: bool) -> RewrapReport:
    """Re-wrap every data key under target, leaving every sealed value as it is.

    Idempotent: a key already wrapped by target's current key is left alone, and is never unwrapped.
    A key that does not open is left as it is and named in the report, never skipped in silence.
    """
    current = f"{target.name}.{target.key_id}."
    moved = 0
    unreadable: list[str] = []
    async with get_db_session() as session:
        rows = (await session.execute(select(UserDataKey))).scalars().all()
        for row in (row for row in rows if not row.wrapped.startswith(current)):
            owner = DataKeyOwner(user_id=row.user_id, version=row.version)
            try:
                secret = await kek_for_wrapped(row.wrapped).unwrap(owner, row.wrapped)
            except KekError as e:
                log.error(
                    f"{LogTag.VAULT} A data key did not open for re-wrap",
                    user_id=row.user_id,
                    error=str(e),
                )
                unreadable.append(row.user_id)
                continue
            moved += 1
            if apply:
                row.wrapped = await target.wrap(owner, secret)
                row.kek = target.name
                row.wrapped_at = datetime.now(UTC)
        if apply:
            await session.commit()
    forget_cached()
    return RewrapReport(moved=moved, unreadable=tuple(sorted(unreadable)))
