"""The named rewrites that bring a stored document to the shape its model and table take.

Each one is pure (a document in, a document out), does one thing a design-note Transfer list
asks for, and is unit tested. mapping.py lists, per collection, the ones it applies, in order.
A shape a rewrite cannot fix raises Quarantined with a reason naming fields, never values.
"""

from collections.abc import Callable
from datetime import UTC, datetime

from bson import ObjectId

from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import Normaliser, Quarantined

UPDATED_AT = "updated_at"
CREATED_AT = "created_at"


def document_time(document: RawDocument) -> datetime:
    """Return when the document was created as far as it says: created_at, else its ObjectId time."""
    created = document.get(CREATED_AT)
    if isinstance(created, datetime):
        return created
    identifier = document.get("_id")
    if isinstance(identifier, ObjectId):
        return identifier.generation_time
    raise Quarantined("no created_at and no ObjectId to date the document by")


def backfill_updated_at(document: RawDocument) -> RawDocument:
    """Date a never-updated document's updated_at by its creation (the column is NOT NULL)."""
    if document.get(UPDATED_AT) is None:
        return {**document, UPDATED_AT: document_time(document)}
    return document


def backfill_created_at(document: RawDocument) -> RawDocument:
    """Date a document with no created_at by its ObjectId (the column is NOT NULL)."""
    if document.get(CREATED_AT) is None:
        return {**document, CREATED_AT: document_time(document)}
    return document


def parse_iso(value: object, field: str) -> datetime | None:
    """Return an ISO-8601 string as an aware datetime; a datetime or None passes through."""
    if value is None or isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        raise Quarantined(f"{field}: neither a date nor an ISO string")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise Quarantined(f"{field}: not an ISO-8601 timestamp") from None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def iso_dates(*fields: str) -> Normaliser:
    """Return the rewrite parsing each named top-level field from an ISO string to a timestamp."""

    def rewrite(document: RawDocument) -> RawDocument:
        return {
            **document,
            **{f: parse_iso(document[f], f) for f in fields if f in document},
        }

    rewrite.__name__ = f"iso_dates({', '.join(fields)})"
    return rewrite


def drop_fields(*fields: str) -> Normaliser:
    """Return the rewrite removing dead top-level fields (no code reads or writes them)."""

    def rewrite(document: RawDocument) -> RawDocument:
        return {key: value for key, value in document.items() if key not in fields}

    rewrite.__name__ = f"drop_fields({', '.join(fields)})"
    return rewrite


def null_empty(*fields: str) -> Normaliser:
    """Return the rewrite storing a field's empty-string "none" sentinel as null, the column's none."""

    def rewrite(document: RawDocument) -> RawDocument:
        return {
            key: None if key in fields and value == "" else value for key, value in document.items()
        }

    rewrite.__name__ = f"null_empty({', '.join(fields)})"
    return rewrite


def default_fields(**defaults: object) -> Normaliser:
    """Return the rewrite giving a missing or null field the value the column requires."""

    def rewrite(document: RawDocument) -> RawDocument:
        filled = {key: value for key, value in defaults.items() if document.get(key) is None}
        return {**document, **filled} if filled else document

    rewrite.__name__ = f"default_fields({', '.join(defaults)})"
    return rewrite


def named(name: str, rewrite: Callable[[RawDocument], RawDocument]) -> Normaliser:
    rewrite.__name__ = name
    return rewrite
