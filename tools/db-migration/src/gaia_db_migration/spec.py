"""What moving one collection means: its normalisations, references, model, rows, and read-back.

A CollectionSpec is built once per collection in mapping.py by collection(), which binds the
document model's type so the rest of the tool handles every collection alike. transfer.py runs a
spec forwards (document to rows) and verify.py runs the same normalisation and parse, then reads
the rows back through the app's own repository and compares.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum

from pymongo.database import Database

from gaia_db_migration.source import RawDocument

#: Row values by column name, as the table holds them.
Row = dict[str, object]
#: The rows one document becomes, by table name.
TableRows = dict[str, list[Row]]
#: A named, pure rewrite of a stored document into the shape its model takes.
Normaliser = Callable[[RawDocument], RawDocument]


class OnMissing(Enum):
    """What a reference to a row that does not exist does to the document that holds it."""

    #: The document goes to quarantine (the key is ON DELETE CASCADE or NO ACTION).
    DROP = "drop"
    #: The reference becomes null (the key is ON DELETE SET NULL).
    NULL = "null"
    #: The id leaves the list it is in (a child row per id whose parent row is gone).
    PRUNE = "prune"
    #: The list item holding it leaves the list (a child row whose key row is ON DELETE CASCADE).
    DROP_ITEM = "drop item"


@dataclass(frozen=True)
class KeySet:
    """A table's key: what a reference names."""

    table: str
    columns: tuple[str, ...]


@dataclass(frozen=True)
class When:
    """A condition on a document: the value at a dotted path equals this."""

    path: str
    value: str


@dataclass(frozen=True)
class Reference:
    """A document field naming a row of another table, and what a dangling one does.

    paths are dotted paths in the stored document, one per column of target. deferred names
    the column a reference inside a foreign-key cycle is loaded into after its target table.
    """

    paths: tuple[str, ...]
    target: KeySet
    on_missing: OnMissing
    deferred: str | None = None
    #: The table the deferred column is on, when it is a child table's.
    deferred_table: str | None = None
    #: The reference applies only to documents that satisfy this.
    when: When | None = None
    #: A dangling nested id is nulled in place, not removed: its model takes null but has no default.
    keeps_key: bool = False

    def __post_init__(self) -> None:
        # The link pass can only leave a dangling deferred column null; it never drops the row.
        if self.deferred is not None and self.on_missing is not OnMissing.NULL:
            raise ValueError(f"a deferred reference to {self.target.table} must be OnMissing.NULL")

    @property
    def name(self) -> str:
        name = f"{self.on_missing.value} {'+'.join(self.paths)} -> {self.target.table}"
        return f"{name} when {self.when.path}={self.when.value}" if self.when else name


class Superseded(Exception):
    """A decided drop: another document holds this one's key, or it records nothing the schema keeps."""


class Quarantined(Exception):
    """The document cannot move: its reason names fields and rules, never values."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


#: Joins a key's column values, the owner's id first: an ObjectId's hex never holds it.
KEY_SEPARATOR = "/"


def joined_key(values: Sequence[object]) -> str:
    """Return the key a row is verified by from its key columns' values."""
    return KEY_SEPARATOR.join(str(value) for value in values)


def split_key(key: str, columns: int) -> tuple[str, ...]:
    """Return a joined key's column values; only the last may hold the separator."""
    return tuple(key.split(KEY_SEPARATOR, columns - 1))


@dataclass(frozen=True)
class Moved:
    """A document ready to load: the key the verifier reads it back by, and its rows."""

    key: str
    rows: TableRows


@dataclass(frozen=True)
class Dedupe:
    """A unique key Mongo never enforced: the newest document under each key moves, the rest drop."""

    keys: tuple[str, ...]
    newest_by: str


@dataclass(frozen=True)
class CollectionSpec:
    """One collection's move, with the document model's type bound inside its callables."""

    collection: str
    #: Every table this collection's rows go to, parent first.
    tables: tuple[str, ...]
    normalisers: tuple[Normaliser, ...]
    references: tuple[Reference, ...]
    #: Parse a normalised, resolved document and build its rows; raises Quarantined.
    move: Callable[[RawDocument], Moved]
    #: Parse a normalised, resolved document into its key and the canonical form it must read back as.
    expect: Callable[[RawDocument], tuple[str, object]]
    #: Read documents back through the app's repository: canonical form by key.
    read_back: Callable[[Sequence[str]], Awaitable[Mapping[str, object]]]
    #: The parent table's columns a document's key names, the owner first; one key is one row.
    key_columns: tuple[str, ...]
    dedupe: Dedupe | None = None
    #: Mongo filter for the documents this spec moves, when another spec moves the rest.
    selects: Mapping[str, object] = field(default_factory=dict)
    #: Names this spec in counts when one collection feeds several specs.
    label: str = ""
    #: False when a document becomes any number of rows of tables[0], so its count is not reconciled.
    row_per_document: bool = True
    #: Builds one more normaliser from other source collections (applied after normalisers).
    context: Callable[[Database[RawDocument]], Normaliser] | None = None
    #: Rebuild the stored Mongo documents of parent rows, by row id (export-back).
    export: (
        Callable[[Sequence[tuple[str, ...]]], Awaitable[Mapping[tuple[str, ...], RawDocument]]]
        | None
    ) = None

    @property
    def name(self) -> str:
        return self.label or self.collection
