"""Build a collection's CollectionSpec from the app's repository for it.

The repository's own row mapping (_row_values) turns a document into its parent row, and its
own read (_find) turns rows back into documents, so the transfer and the app agree on the row
shape by construction. A collection with child tables passes the function that adds them.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from types import NoneType
from typing import Generic, TypeVar, cast, get_args

from bson import ObjectId
from pydantic import BaseModel
from pydantic.fields import FieldInfo
from pymongo.database import Database
from sqlalchemy import select, tuple_
from sqlalchemy.engine import RowMapping

from app.db.postgresql import Base
from app.db.repositories.postgres_base import _PostgresBase
from app.models.document_models import Document
from gaia_db_migration.fidelity import UnfaithfulParseError, as_stored, canonical, parse
from gaia_db_migration.legacy_zones import legacy_zones
from gaia_db_migration.load import DocumentKey, document_key
from gaia_db_migration.model_policy import zone_paths
from gaia_db_migration.normalise import backfill_created_at, backfill_updated_at, parse_iso
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import (
    CollectionSpec,
    Dedupe,
    Moved,
    Normaliser,
    Quarantined,
    Reference,
    Row,
    TableRows,
    joined_key,
    split_key,
)
from shared.py.ids import is_object_id, object_id_time

TDoc = TypeVar("TDoc", bound=Document)
TUpdate = TypeVar("TUpdate", bound=BaseModel)

UPDATED_AT = "updated_at"
CREATED_AT = "created_at"
ID = "id"


def prepared(document: RawDocument, model: type[BaseModel]) -> RawDocument:
    """Return a stored document as its model reads it: the Mongo _id is the model's id, when it has one.

    A model keyed by a business key (a conversation_id) has no id: its row keeps only that key.
    """
    fields = {key: value for key, value in document.items() if key != "_id"}
    if ID in model.model_fields:
        fields.setdefault(ID, str(document["_id"]))
    return fields


@dataclass(frozen=True)
class Rules:
    """How a collection's documents are chosen and brought to their model's shape.

    dropped: field paths (globs) the transfer decided not to keep. selects: the Mongo filter
    when another spec moves the collection's other documents. label: this spec's name then.
    """

    normalisers: Sequence[Normaliser] = ()
    references: Sequence[Reference] = ()
    dropped: frozenset[str] = frozenset()
    dedupe: Dedupe | None = None
    selects: Mapping[str, object] = field(default_factory=dict)
    label: str = ""
    context: Callable[[Database[RawDocument]], Normaliser] | None = None


@dataclass(frozen=True)
class Shape(Generic[TDoc]):
    """What a document's rows hold beyond the repository's _row_values, and how it reads back.

    children: the child rows a document adds, given its parent row. extra_columns: columns no
    model field holds, read off the stored document; back puts them back for export-back.
    row_document: the part of the document _row_values maps, when it refuses what children
    write. not_compared: fields the read derives from other rows or columns, left out of the
    comparison.
    """

    children: Callable[[TDoc, Row], TableRows] | None = None
    child_tables: tuple[str, ...] = ()
    extra_columns: Callable[[RawDocument], Row] | None = None
    doc_columns: Callable[[TDoc], Row] | None = None
    row_document: Callable[[TDoc], TDoc] | None = None
    back: Callable[[RawDocument, RowMapping], RawDocument] | None = None
    key: Callable[[TDoc], str] | None = None
    not_compared: frozenset[str] = frozenset()


class _RepositoryMove(Generic[TDoc, TUpdate]):
    """One collection moved through its repository: parse, rows, read-back and export-back."""

    def __init__(
        self, repository: _PostgresBase[TDoc, TUpdate], rules: Rules, shape: Shape[TDoc]
    ) -> None:
        self.repository = repository
        self.shape = shape
        self.model: type[TDoc] = repository.document_model
        self.table = repository.table.__tablename__
        self.identity = repository.identity_field
        #: The columns one row is verified by: the identity, after the owner when the key holds one.
        self.key_columns = document_key(repository._table)
        #: The column a row is exported and tombstoned by: the Mongo _id when the row keeps one.
        self.row_key = ID if ID in repository._columns else self.identity
        # The table's updated_at is the model's when it has one; otherwise the row keeps the stored one.
        self.models_updated_at = UPDATED_AT in self.model.model_fields
        created_at = self.model.model_fields.get(CREATED_AT)
        #: The model holds created_at NOT NULL: a document without one is dated by its ObjectId.
        self.requires_created_at = created_at is not None and not _admits_none(created_at)
        #: A table with no updated_at (a write-once ledger like deploy_steps) is stamped with nothing.
        self.stamped = UPDATED_AT in repository._columns
        self.dropped = rules.dropped if self.models_updated_at else rules.dropped | {UPDATED_AT}

    def key_of(self, doc: TDoc) -> str:
        key = self.shape.key
        if key is not None:
            return key(doc)
        return joined_key([getattr(doc, column) for column in self.key_columns])

    def parsed(self, document: RawDocument) -> TDoc:
        try:
            return parse(self.model, prepared(document, self.model), self.dropped)
        except UnfaithfulParseError as error:
            raise Quarantined("; ".join(f"{f.path}: {f.reason}" for f in error.findings)) from None

    def move(self, document: RawDocument) -> Moved:
        doc = self.parsed(document)
        shape = self.shape
        mapped = doc if shape.row_document is None else shape.row_document(doc)
        row = self.repository._row_values(mapped)
        if self.row_key == ID:
            row[ID] = str(document["_id"])
        if self.stamped and not self.models_updated_at:
            row[UPDATED_AT] = parse_iso(document.get(UPDATED_AT), UPDATED_AT)
        if shape.extra_columns is not None:
            row.update(shape.extra_columns(document))
        if shape.doc_columns is not None:
            row.update(shape.doc_columns(mapped))
        if self.stamped:
            _stamp_updated_at(
                row, row.get(UPDATED_AT) or row.get(CREATED_AT) or _id_time(str(document["_id"]))
            )
        rows: TableRows = {self.table: [row]}
        if shape.children is not None:
            for child_table, child_rows in shape.children(doc, row).items():
                # A write-once child (an event ledger) has no updated_at to stamp.
                if UPDATED_AT in Base.metadata.tables[child_table].c:
                    for child in child_rows:
                        _stamp_updated_at(child, row[UPDATED_AT])
                rows[child_table] = child_rows
        return Moved(key=self.key_of(doc), rows=rows)

    def compared(self, doc: TDoc) -> object:
        stored = as_stored(doc)
        if isinstance(stored, dict):
            for field_name in self.shape.not_compared:
                stored.pop(field_name, None)
        return canonical(stored)

    def expect(self, document: RawDocument) -> tuple[str, object]:
        doc = self.parsed(document)
        return self.key_of(doc), self.compared(doc)

    async def read_back(self, keys: Sequence[str]) -> dict[str, object]:
        repository = self.repository
        columns = tuple_(*(repository._column(c) for c in self.key_columns))
        named = [split_key(key, len(self.key_columns)) for key in keys]
        docs = await repository._find(columns.in_(named))
        return {self.key_of(doc): self.compared(doc) for doc in docs}

    async def export(self, keys: Sequence[DocumentKey]) -> dict[DocumentKey, RawDocument]:
        repository = self.repository
        columns = document_key(repository._table)
        key_of_row = tuple_(*(repository._column(c) for c in columns))
        wanted = key_of_row.in_([tuple(key) for key in keys])
        rows = await repository._rows(select(repository._table).where(wanted))
        by_key = {tuple(str(row[c]) for c in columns): row for row in rows}
        exported: dict[DocumentKey, RawDocument] = {}
        for doc in await repository._find(wanted):
            # The repository's own row mapping names the key columns, whatever the fields are called.
            shape = self.shape
            values = repository._row_values(
                doc if shape.row_document is None else shape.row_document(doc)
            )
            row = by_key[tuple(str(values[c]) for c in columns)]
            stored = stored_document(doc, str(row[ID]) if self.row_key == ID else None)
            if self.stamped and not self.models_updated_at:
                stored[UPDATED_AT] = row[UPDATED_AT]
            back = self.shape.back
            exported[tuple(str(row[c]) for c in columns)] = (
                stored if back is None else back(stored, row)
            )
        return exported


def collection(
    name: str,
    repository: _PostgresBase[TDoc, TUpdate],
    rules: Rules | None = None,
    shape: Shape[TDoc] | None = None,
) -> CollectionSpec:
    """Return the spec moving name's documents through repository."""
    rules = rules or Rules()
    moving: _RepositoryMove[TDoc, TUpdate] = _RepositoryMove(repository, rules, shape or Shape())
    zones = zone_paths(moving.model)
    normalisers = (*rules.normalisers, *((legacy_zones(zones),) if zones else ()))
    return CollectionSpec(
        collection=name,
        tables=(moving.table, *moving.shape.child_tables),
        normalisers=(
            *normalisers,
            *((backfill_updated_at,) if moving.models_updated_at else ()),
            *((backfill_created_at,) if moving.requires_created_at else ()),
        ),
        references=tuple(rules.references),
        move=moving.move,
        expect=moving.expect,
        read_back=moving.read_back,
        key_columns=moving.key_columns,
        dedupe=rules.dedupe,
        selects=dict(rules.selects),
        label=rules.label,
        context=rules.context,
        export=moving.export,
    )


def mongo_id(row_id: str) -> object:
    """Return the _id a row id was stored under: an ObjectId for one in ObjectId format."""
    return ObjectId(row_id) if is_object_id(row_id) else row_id


def plain(value: object) -> object:
    """Return a dumped value as BSON stores it: enum values, lists for tuples and sets, days as ISO text."""
    if isinstance(value, Enum):
        return plain(value.value)
    if isinstance(value, date) and not isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): plain(child) for key, child in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [plain(child) for child in value]
    return value


def stored_document(doc: BaseModel, row_id: str | None) -> RawDocument:
    """Return a document in its Mongo shape: its fields by stored name, under the row's _id when it has one.

    A document keyed by a business key carries no _id; export-back matches it in Mongo by that key.
    """
    dumped = plain(doc.model_dump(by_alias=True))
    if not isinstance(dumped, dict):
        raise TypeError(f"{type(doc).__name__} did not dump to a document")
    document = cast("RawDocument", dumped)
    return document if row_id is None else {**document, "_id": mongo_id(row_id)}


def _id_time(row_id: str) -> datetime | None:
    return object_id_time(row_id) if is_object_id(row_id) else None


def _admits_none(field: FieldInfo) -> bool:
    return field.annotation is NoneType or NoneType in get_args(field.annotation)


def _stamp_updated_at(row: Row, when: object) -> None:
    """Give a row without an updated_at the time its document last changed, as far as it says."""
    if row.get(UPDATED_AT) is None:
        if when is None:
            raise Quarantined("no updated_at, created_at or ObjectId time to stamp the row with")
        row[UPDATED_AT] = when
