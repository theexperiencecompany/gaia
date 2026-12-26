"""Generic Postgres repository base: typed documents in and out, over one table.

Public methods take and return the domain's Pydantic document models; SQL, rows and the
connection exist only in this layer. Every statement runs in the caller's unit of work, or in a
short one of its own (app/db/unit_of_work.py). A driver error leaving a public method is a
RepositoryError, or AlreadyExistsError for a unique violation. The underscore primitives are the
subclass seam: they take SQLAlchemy clauses and return documents. See CLAUDE.md here.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import ClassVar, Generic, TypeVar, cast, override

import asyncpg
from pydantic import BaseModel
from sqlalchemy import (
    Column as SqlColumn,
    ColumnElement,
    Delete,
    Executable,
    Result,
    Select,
    Table,
    Update,
    delete,
    func,
    null,
    select,
    update as sql_update,
)
from sqlalchemy.dialects.postgresql import JSONB, Insert as PgInsert, insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.db.postgresql import Base
from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.repositories.translation import translate_public_methods
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.document_models import Document, OwnedDocument
from app.utils.errors import EmptyUpdateError, MalformedIdError, RepositoryMisconfiguredError
from shared.py.ids import is_object_id, new_object_id

TDoc = TypeVar("TDoc", bound=Document)
TUserDoc = TypeVar("TUserDoc", bound=OwnedDocument)
TUpdate = TypeVar("TUpdate", bound=BaseModel)

#: Postgres's SQLSTATE for a unique or primary-key violation.
UNIQUE_VIOLATION = "23505"
#: Sort directions in a (field, direction) pair.
ASCENDING = 1
DESCENDING = -1
_REQUIRED_CLASSVARS = ("table", "document_model", "update_model", "uses_object_id")
_ID = "id"
_CREATED_AT = "created_at"
_UPDATED_AT = "updated_at"


#: What a failed statement or connection raises: SQLAlchemy wraps statement errors, but a refused
#: or timed-out connect surfaces as the socket's OSError or asyncpg's own error.
_DRIVER_ERRORS = (SQLAlchemyError, OSError, asyncpg.PostgresError, asyncpg.InterfaceError)


def _postgres_repository_error(error: Exception) -> RepositoryError | None:
    if not isinstance(error, _DRIVER_ERRORS):
        return None
    message = f"{type(error).__name__}: {error}"
    sqlstate = getattr(getattr(error, "orig", None), "sqlstate", None)
    if isinstance(error, IntegrityError) and sqlstate == UNIQUE_VIOLATION:
        return AlreadyExistsError(message)
    return RepositoryError(message)


class _PostgresBase(Generic[TDoc, TUpdate]):
    """Shared CRUD machinery; subclass PostgresRepository or UserScopedPostgresRepository, not this."""

    table: ClassVar[type[Base]]
    document_model: type[TDoc]
    update_model: type[TUpdate]
    #: The id column holds ObjectId-format ids, generated on insert when the document has none.
    uses_object_id: ClassVar[bool]
    #: The column get/update/delete address a row by; a business key (webhook_id) where the code uses one.
    identity_field: ClassVar[str] = _ID
    #: Whether the base stamps created_at when unset; updated_at is the touch_updated_at trigger's.
    auto_stamp_timestamps: ClassVar[bool] = True
    #: Document fields with no column of their own: the subclass composes them from several
    #: columns or child rows in _document_columns and _to_model, and writes them in named methods.
    composed_fields: ClassVar[frozenset[str]] = frozenset()
    #: Nullable text columns where "" and NULL both meant absent: a write stores NULL for "".
    blank_is_null: ClassVar[frozenset[str]] = frozenset()
    _table: ClassVar[Table]
    _columns: ClassVar[dict[str, SqlColumn[object]]]
    _generated_columns: ClassVar[frozenset[str]]

    def __init_subclass__(cls, abstract: bool = False, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        translate_public_methods(cls, _postgres_repository_error)
        if abstract:
            return
        missing = [name for name in _REQUIRED_CLASSVARS if getattr(cls, name, None) is None]
        if missing:
            raise RepositoryMisconfiguredError(
                message=f"{cls.__name__} is missing repository ClassVars: {', '.join(missing)}",
                fix=f"set {', '.join(missing)} on {cls.__name__}",
            )
        table = cls.table.__table__
        if not isinstance(table, Table):
            raise RepositoryMisconfiguredError(message=f"{cls.__name__}.table maps no Table")
        cls._table = table
        cls._columns = {column.name: column for column in table.columns}
        cls._generated_columns = frozenset(
            column.name for column in table.columns if column.computed is not None
        )
        cls._check_document_fits_table()

    @classmethod
    def _check_document_fits_table(cls) -> None:
        """Refuse a document field with no column, or an extra="allow" model: either would drop data."""
        if cls.document_model.model_config.get("extra") == "allow":
            raise RepositoryMisconfiguredError(
                message=f"{cls.document_model.__name__} allows extra fields {cls.table.__name__} cannot store",
                fix="declare every stored field on the document model",
            )
        unmapped = sorted(
            set(cls.document_model.model_fields) - set(cls._columns) - cls.composed_fields
        )
        if unmapped:
            raise RepositoryMisconfiguredError(
                message=f"{cls.__name__}: {', '.join(unmapped)} have no column in {cls._table.name}",
                fix="add the columns in a migration, or drop the fields from the document",
            )
        not_nullable_text = sorted(
            name
            for name in cls.blank_is_null
            if name not in cls._columns or not cls._columns[name].nullable
        )
        if not_nullable_text:
            raise RepositoryMisconfiguredError(
                message=f"{cls.__name__}.blank_is_null names {', '.join(not_nullable_text)}, not nullable columns of {cls._table.name}"
            )
        if cls.identity_field not in cls._columns:
            raise RepositoryMisconfiguredError(
                message=f"{cls.__name__}.identity_field {cls.identity_field!r} is not a column"
            )
        if cls.identity_field != _ID and _ID in cls._columns:
            raise RepositoryMisconfiguredError(
                message=f"{cls._table.name} is keyed by {cls.identity_field} and also has an id",
                why="a row has one identity; a second one drifts from the first",
                fix=f"make {cls.identity_field} the primary key and drop the id column",
            )

    # ---- ids and row <-> document conversion (the one place rows are handled) ----

    def is_valid_id(self, doc_id: str) -> bool:
        """Whether doc_id is a well-formed identity for this table."""
        if self.identity_field == _ID and self.uses_object_id:
            return is_object_id(doc_id)
        return bool(doc_id)

    def _column(self, name: str) -> SqlColumn[object]:
        return self._columns[name]

    def _identity_is(self, doc_id: str) -> ColumnElement[bool]:
        return self._column(self.identity_field) == doc_id

    def _document_columns(self) -> list[ColumnElement[object]]:
        """Return what a document is read from; a subclass with composed fields appends their expressions."""
        return [
            self._columns[name]
            for name in self.document_model.model_fields
            if name not in self.composed_fields
        ]

    def _document_select(self) -> Select[tuple[object, ...]]:
        """Return the one SELECT a full document is read with; a table with child rows extends it (json_agg)."""
        return cast("Select[tuple[object, ...]]", select(*self._document_columns()))

    def _to_model(self, row: RowMapping) -> TDoc:
        return self.document_model.model_validate(
            {name: row[self._columns[name]] for name in self.document_model.model_fields}
        )

    def _order_by(self, sort: Sequence[tuple[str, int]]) -> list[ColumnElement[object]]:
        """Order with a null below every value, so first ascending and last descending.

        A column that is never null orders plainly: an explicit null order a plain index does
        not hold would stop the index from serving the sort.
        """
        ordered: list[ColumnElement[object]] = []
        for field, direction in sort:
            column = self._column(field)
            if direction == DESCENDING:
                ordered.append(column.desc().nulls_last() if column.nullable else column.desc())
            else:
                ordered.append(column.asc().nulls_first() if column.nullable else column.asc())
        return ordered

    def _dump(self, model: BaseModel, *, exclude_unset: bool = False) -> dict[str, object]:
        """Dump a model as column values: a JSONB column's value in JSON mode, since datetimes and enums nest there.

        A JSONB column's None is SQL NULL, not the JSON value null, so IS NULL and a merge onto
        an unset value behave as they do for every other column. A computed field or a
        generated column is derived from stored columns, so it is never written.
        """
        derived = set(type(model).model_computed_fields) | self._generated_columns
        values = cast(
            "dict[str, object]",
            model.model_dump(
                exclude_unset=exclude_unset, exclude=set(self.composed_fields) | derived
            ),
        )
        json_columns = {
            name
            for name in values
            if name in self._columns and isinstance(self._columns[name].type, JSONB)
        }
        for name in self.blank_is_null:
            if values.get(name) == "":
                values[name] = None
        if json_columns:
            dumped = cast(
                "dict[str, object]",
                model.model_dump(mode="json", exclude_unset=exclude_unset, include=json_columns),
            )
            values.update(
                {name: null() if value is None else value for name, value in dumped.items()}
            )
        return values

    def _row_values(self, doc: TDoc) -> dict[str, object]:
        """Return the column values a new document's row holds; a subclass with composed fields adds theirs."""
        return self._dump(doc)

    def _insert_values(self, doc: TDoc) -> dict[str, object]:
        values = self._row_values(doc)
        if not values.get(self.identity_field):
            if not (self.identity_field == _ID and self.uses_object_id):
                raise MalformedIdError(
                    message=f"{type(self).__name__} cannot generate its {self.identity_field}; "
                    "the document must carry one"
                )
            values[_ID] = new_object_id()
        if (
            self.auto_stamp_timestamps
            and _CREATED_AT in self._columns
            and (values.get(_CREATED_AT) is None or _CREATED_AT not in doc.model_fields_set)
        ):
            # The statement's now(), the same instant updated_at's default takes, unless the
            # caller dated the row itself; a model's own default is not a caller's date.
            values[_CREATED_AT] = func.now()
        values.pop(_UPDATED_AT, None)
        return values

    def _set_values(self, update: BaseModel) -> dict[str, object]:
        values = self._dump(update, exclude_unset=True)
        if not values:
            raise EmptyUpdateError(
                message="update contains no fields to set",
                why="a write that changes nothing is a bug (a typo'd or empty update)",
                fix="set at least one field on the update model",
            )
        values.pop(_UPDATED_AT, None)
        return self._touching(values)

    def _touching(self, values: Mapping[str, object]) -> dict[str, object]:
        """Return values, or a self-assignment of the identity when empty (a heartbeat's touch)."""
        return dict(values) or {self.identity_field: self._column(self.identity_field)}

    # ---- statement builders and runners (subclasses compose these for named finders) ----

    def _insert_statement(self, doc: TDoc) -> PgInsert:
        """INSERT for doc; a subclass adds ON CONFLICT (to claim or upsert), then RETURNING the document."""
        return pg_insert(self._table).values(self._insert_values(doc))

    def _update_statement(self, update: BaseModel, *where: ColumnElement[bool]) -> Update:
        return (
            sql_update(self._table)
            .where(*where)
            .values(self._set_values(update))
            .returning(*self._document_columns())
        )

    def _delete_statement(self, *where: ColumnElement[bool]) -> Delete:
        return delete(self._table).where(*where)

    @unit_of_work
    async def _execute(self, statement: Executable) -> Result[tuple[object, ...]]:
        """Run statement in the caller's unit, or alone as a transaction re-run when it loses a conflict."""
        return await current_unit().execute(statement)

    async def _one(self, statement: Executable) -> TDoc | None:
        """Run a statement returning document rows and map the first; None when it returned none."""
        row = (await self._execute(statement)).mappings().first()
        return None if row is None else self._to_model(row)

    async def _all(self, statement: Executable) -> list[TDoc]:
        rows = (await self._execute(statement)).mappings().all()
        return [self._to_model(row) for row in rows]

    async def _rows(self, statement: Executable) -> list[RowMapping]:
        """Run a projection and return its rows, for a named finder that maps them to its own model."""
        return list((await self._execute(statement)).mappings().all())

    async def _scalars(self, statement: Executable) -> list[object]:
        return list((await self._execute(statement)).scalars().all())

    async def _rowcount(self, statement: Executable) -> int:
        result = await self._execute(statement)
        return int(getattr(result, "rowcount", 0))

    # ---- the primitives every public method is built from ----

    async def create(self, doc: TDoc) -> TDoc:
        return await self._insert(doc)

    async def _insert(self, doc: TDoc) -> TDoc:
        stored = await self._one(self._insert_statement(doc).returning(*self._document_columns()))
        if stored is None:
            raise RepositoryError(f"{self._table.name} insert returned no row")
        return stored

    async def _fetch(self, doc_id: str, *where: ColumnElement[bool]) -> TDoc | None:
        return await self._one(self._document_select().where(self._identity_is(doc_id), *where))

    def _owned_by(self, user_id: str) -> ColumnElement[bool]:
        return self._column("user_id") == user_id

    async def _read_entity(self, doc_id: str, owner: str | None) -> TDoc | None:
        """Read one document by identity, pinned to owner when given: the read a cached base caches."""
        return await self._fetch(doc_id, *(() if owner is None else (self._owned_by(owner),)))

    async def _find_one(
        self, *where: ColumnElement[bool], sort: Sequence[tuple[str, int]] = ()
    ) -> TDoc | None:
        statement = self._document_select().where(*where).order_by(*self._order_by(sort)).limit(1)
        return await self._one(statement)

    async def _find(
        self,
        *where: ColumnElement[bool],
        sort: Sequence[tuple[str, int]] = (),
        limit: int = 0,
        skip: int = 0,
    ) -> list[TDoc]:
        if limit and not sort:
            raise ValueError("a limit without a sort picks arbitrary rows: name the sort")
        statement = self._document_select().where(*where).order_by(*self._order_by(sort))
        if skip:
            statement = statement.offset(skip)
        if limit:
            statement = statement.limit(limit)
        return await self._all(statement)

    async def _update_one(self, update: BaseModel, *where: ColumnElement[bool]) -> TDoc | None:
        """UPDATE the row where matches, RETURNING it: None when no row qualified (a refused compare-and-set)."""
        return await self._one(self._update_statement(update, *where))

    async def _apply_update(
        self, doc_id: str, update: TUpdate, *where: ColumnElement[bool]
    ) -> TDoc | None:
        return await self._update_one(update, self._identity_is(doc_id), *where)

    async def _remove(self, doc_id: str, *where: ColumnElement[bool]) -> bool:
        return await self._rowcount(self._delete_statement(self._identity_is(doc_id), *where)) > 0

    async def _delete_where(self, *where: ColumnElement[bool]) -> int:
        """Delete every row matching where; the filter-based sibling of a by-id delete."""
        return await self._rowcount(self._delete_statement(*where))

    async def _count(self, *where: ColumnElement[bool]) -> int:
        counted = await self._scalars(select(func.count()).select_from(self._table).where(*where))
        return int(str(counted[0]))

    async def _exists(self, *where: ColumnElement[bool]) -> bool:
        (found,) = await self._scalars(select(select(self._table).where(*where).exists()))
        return bool(found)

    async def _distinct(self, field: str, *where: ColumnElement[bool]) -> list[str]:
        column = self._column(field)
        return [
            str(value) for value in await self._scalars(select(column).where(*where).distinct())
        ]


class PostgresRepository(_PostgresBase[TDoc, TUpdate], abstract=True):
    """Global (non-user-scoped) repository. Every operation is keyed by identity alone."""

    async def get(self, doc_id: str) -> TDoc | None:
        """Return the document with this id; None when there is none."""
        return await self._read_entity(doc_id, None)

    async def update(self, doc_id: str, update: TUpdate) -> TDoc | None:
        """Set the named fields and return the document as stored; None when there is none."""
        return await self._apply_update(doc_id, update)

    async def upsert(self, doc_id: str, update: TUpdate) -> None:
        """Set update's fields on doc_id, inserting the row when it does not exist yet."""
        if not self.is_valid_id(doc_id):
            raise MalformedIdError(
                message=f"cannot upsert {type(self).__name__} under the malformed id {doc_id!r}"
            )
        values = self._set_values(update)
        inserted: dict[str, object] = {**values, self.identity_field: doc_id}
        statement = (
            pg_insert(self._table)
            .values(inserted)
            .on_conflict_do_update(index_elements=[self._column(self.identity_field)], set_=values)
        )
        await self._rowcount(statement)

    async def delete(self, doc_id: str) -> bool:
        """Remove the document; False when there was none."""
        return await self._remove(doc_id)

    async def count(self) -> int:
        """Count every row of the table."""
        return await self._count()


class UserScopedPostgresRepository(_PostgresBase[TUserDoc, TUpdate], abstract=True):
    """User-scoped repository; every statement pins user_id, so cross-user access returns None/False."""

    async def get(self, doc_id: str, *, user_id: str) -> TUserDoc | None:
        """Return the user's document with this id; None when it is not theirs or not there."""
        return await self._read_entity(doc_id, user_id)

    @override
    async def _read_entity(self, doc_id: str, owner: str | None) -> TUserDoc | None:
        """Refuse a read for nobody: with no owner to pin it to, it would find anybody's row."""
        if owner is None:
            raise RepositoryMisconfiguredError(
                message=f"{type(self).__name__} read names no user_id",
                why="a user-scoped read must say whose rows it reads",
            )
        return await super()._read_entity(doc_id, owner)

    async def update(self, doc_id: str, *, user_id: str, update: TUpdate) -> TUserDoc | None:
        """Set the named fields on the user's document; None when it is not theirs or not there."""
        return await self._apply_update(doc_id, update, self._owned_by(user_id))

    async def delete(self, doc_id: str, *, user_id: str) -> bool:
        """Remove the user's document; False when it is not theirs or not there."""
        return await self._remove(doc_id, self._owned_by(user_id))

    async def list_for_user(
        self,
        user_id: str,
        *,
        sort: Sequence[tuple[str, int]] | None = None,
        limit: int = 0,
        skip: int = 0,
    ) -> list[TUserDoc]:
        """Return the user's documents, all of them unless a limit is named."""
        return await self._find(self._owned_by(user_id), sort=sort or (), limit=limit, skip=skip)

    async def count_for_user(self, user_id: str) -> int:
        """Count the user's documents."""
        return await self._count(self._owned_by(user_id))

    async def page_after(
        self, after_id: str | None, *, limit: int, user_id: str | None = None
    ) -> list[TUserDoc]:
        """One page of documents in identity order after after_id (from the start when None); the scan a backfill walks."""
        identity = self._column(self.identity_field)
        where = [
            *(() if user_id is None else (self._owned_by(user_id),)),
            *(() if after_id is None else (identity > after_id,)),
        ]
        return await self._find(*where, sort=[(self.identity_field, 1)], limit=limit)
