"""The cached Postgres bases: entity and query caches that refresh only after commit.

A write marks its scope written in the unit of work and refreshes the cache only after the unit
commits (store the after image, bump the entity version, bump the generation), so a rollback never
leaves an uncommitted row in Redis. Until then the unit's own reads of that scope go to Postgres,
and are not published, since the cache holds committed state only. Reads elsewhere read through
the entity cache through the key families in cache.py. Scope is "global", or the document's user_id.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar, cast

from pydantic import BaseModel
from sqlalchemy import ColumnElement

from app.constants.cache import REPO_GLOBAL_SCOPE
from app.db.redis import delete_cache, get_cache, set_cache
from app.db.repositories.cache import (
    CachePolicy,
    bump_entity_version,
    bump_generation,
    publish_entity_if_unwritten,
    read_entity_version,
)
from app.db.repositories.postgres_base import (
    PostgresRepository,
    TDoc,
    TUpdate,
    TUserDoc,
    UserScopedPostgresRepository,
    _PostgresBase,
)
from app.db.unit_of_work import (
    UnitOfWork,
    run_in_unit_of_work,
    unit_of_work,
    written_in_open_unit,
)
from app.utils.errors import RepositoryMisconfiguredError


class _CachedPostgres(_PostgresBase[TDoc, TUpdate], abstract=True):
    """Entity cache and generation bumps after every committed write; subclass a scope-rule base."""

    cache_policy: ClassVar[CachePolicy]

    def __init_subclass__(cls, abstract: bool = False, **kwargs: object) -> None:
        super().__init_subclass__(abstract=abstract, **kwargs)
        if not abstract and not isinstance(getattr(cls, "cache_policy", None), CachePolicy):
            raise RepositoryMisconfiguredError(
                message=f"{cls.__name__} is a cached repository without a cache_policy",
                fix=f"set cache_policy = CachePolicy(...) on {cls.__name__}",
            )

    def _doc_scope(self, doc: TDoc) -> str:
        raise NotImplementedError

    def _owner_scope(self, owner: str | None) -> str:
        raise NotImplementedError

    def _doc_identity(self, doc: TDoc) -> str:
        return str(getattr(doc, self.identity_field))

    async def _after_write(self, stored: Sequence[TDoc], removed: Sequence[TDoc]) -> None:
        """Mark each touched scope written now; refresh its cache once the unit commits."""
        policy = self.cache_policy
        async with unit_of_work() as uow:
            for doc in (*stored, *removed):
                uow.mark_written(policy.scope_key(self._doc_scope(doc)))

            async def refresh() -> None:
                for doc in stored:
                    scope, doc_id = self._doc_scope(doc), self._doc_identity(doc)
                    await bump_entity_version(policy, scope, doc_id)
                    await set_cache(policy.entity_key(scope, doc_id), doc, ttl=policy.entity_ttl)
                for doc in removed:
                    scope, doc_id = self._doc_scope(doc), self._doc_identity(doc)
                    await bump_entity_version(policy, scope, doc_id)
                    await delete_cache(policy.entity_key(scope, doc_id))
                for scope in {self._doc_scope(doc) for doc in (*stored, *removed)}:
                    await bump_generation(policy, scope)

            uow.after_commit(refresh)

    async def _read_entity(self, doc_id: str, owner: str | None) -> TDoc | None:
        policy = self.cache_policy
        scope = self._owner_scope(owner)
        if written_in_open_unit(policy.scope_key(scope)):
            return await super()._read_entity(doc_id, owner)
        cached = await get_cache(policy.entity_key(scope, doc_id), model=self.document_model)
        if cached is not None:
            return cast(TDoc, cached)
        version = await read_entity_version(policy, scope, doc_id)
        doc = await super()._read_entity(doc_id, owner)
        if doc is not None and version is not None:
            await publish_entity_if_unwritten(policy, scope, doc_id, doc, version)
        return doc

    # A write and its cache bookkeeping are one transaction body, re-run whole on a lost conflict.
    async def _insert(self, doc: TDoc) -> TDoc:
        insert = super()._insert

        async def body(_: UnitOfWork) -> TDoc:
            stored = await insert(doc)
            await self._after_write([stored], [])
            return stored

        return await run_in_unit_of_work(body)

    async def _update_one(self, update: BaseModel, *where: ColumnElement[bool]) -> TDoc | None:
        update_one = super()._update_one

        async def body(_: UnitOfWork) -> TDoc | None:
            stored = await update_one(update, *where)
            if stored is not None:
                await self._after_write([stored], [])
            return stored

        return await run_in_unit_of_work(body)

    async def _delete_returning(self, *where: ColumnElement[bool]) -> list[TDoc]:
        async def body(_: UnitOfWork) -> list[TDoc]:
            removed = await self._all(
                self._delete_statement(*where).returning(*self._document_columns())
            )
            await self._after_write([], removed)
            return removed

        return await run_in_unit_of_work(body)

    async def _remove(self, doc_id: str, *where: ColumnElement[bool]) -> bool:
        return bool(await self._delete_returning(self._identity_is(doc_id), *where))

    async def _delete_where(self, *where: ColumnElement[bool]) -> int:
        return len(await self._delete_returning(*where))


class CachedPostgresRepository(
    _CachedPostgres[TDoc, TUpdate], PostgresRepository[TDoc, TUpdate], abstract=True
):
    """A global repository whose cache has one scope, the global one."""

    def _doc_scope(self, _doc: TDoc) -> str:
        return REPO_GLOBAL_SCOPE

    def _owner_scope(self, _owner: str | None) -> str:
        return REPO_GLOBAL_SCOPE


class CachedUserScopedPostgresRepository(
    _CachedPostgres[TUserDoc, TUpdate],
    UserScopedPostgresRepository[TUserDoc, TUpdate],
    abstract=True,
):
    """A user-scoped repository whose cache scope is the document's user_id."""

    def _doc_scope(self, doc: TUserDoc) -> str:
        return doc.user_id

    def _owner_scope(self, owner: str | None) -> str:
        if owner is None:
            raise RepositoryMisconfiguredError(
                message=f"{type(self).__name__} read names no user_id",
                why="a cached user-scoped read must say whose cache it reads",
            )
        return owner
