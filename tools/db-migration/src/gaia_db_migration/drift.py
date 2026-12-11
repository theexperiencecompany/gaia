"""Tell a rehearsal's live drift from a copy bug: whether a row says it changed after the catch-up read.

Prod keeps writing while a rehearsal runs, so verify after a catch-up meets rows written after
the instant the catch-up read (its --record-since). A row is drift only when one of its own
stamps falls wholly after that instant's second, or, for a row the source no longer holds, when
the source's TTL could not have expired it before then; every other difference stays a failure.
The cutover window freezes writes, so its verify is never given an instant.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import MappingProxyType

from bson import ObjectId, Timestamp
from pymongo.database import Database

from gaia_db_migration.normalise import parse_iso
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import Quarantined
from shared.py.ids import is_object_id, object_id_time

#: The fields each writer sets to the time of its write; last_active_at and last_seen move alone.
STAMPS = ("created_at", "updated_at", "createdAt", "updatedAt", "last_active_at", "last_seen")
#: A TTL field's expiry by field name: the source deletes a row once field + TTL has passed.
Expiry = Mapping[str, timedelta]
NO_EXPIRY: Expiry = MappingProxyType({})


@dataclass(frozen=True)
class DriftWindow:
    """The instant from which a row's own stamps prove the source wrote it after the catch-up read."""

    #: The first instant certainly after the read: the source's clock counts whole seconds.
    after: datetime

    @classmethod
    def since(cls, instant: Timestamp) -> "DriftWindow":
        return cls(datetime.fromtimestamp(instant.time + 1, UTC))

    def wrote(self, row: Mapping[str, object]) -> bool:
        """Tell whether a source document or target row was written after the catch-up read."""
        return any(stamp >= self.after for stamp in stamps(row))

    def expired(self, row: Mapping[str, object], expiry: Expiry) -> bool:
        """Tell whether the source's TTL could only have deleted a row after the catch-up read."""
        return any(
            stamp + ttl >= self.after
            for field, ttl in expiry.items()
            for stamp in _times(row.get(field), field)
        )


def stamps(row: Mapping[str, object]) -> Iterator[datetime]:
    """Yield every write time a document or row carries: its stamp fields and its ObjectId's second."""
    for name in STAMPS:
        yield from _times(row.get(name), name)
    identifier = row.get("_id", row.get("id"))
    if isinstance(identifier, ObjectId):
        yield identifier.generation_time
    elif isinstance(identifier, str) and is_object_id(identifier):
        yield object_id_time(identifier)


def _times(value: object, name: str) -> Iterator[datetime]:
    if isinstance(value, str):
        try:
            value = parse_iso(value, name)
        except Quarantined:
            return
    if isinstance(value, datetime):
        yield value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def ttl_expiry(source: Database[RawDocument], collection: str) -> dict[str, timedelta]:
    """Read the source collection's TTL indexes: each one-field index that expires its rows."""
    expiry: dict[str, timedelta] = {}
    for index in source[collection].list_indexes():
        seconds = index.get("expireAfterSeconds")
        fields = list(index["key"])
        if seconds is not None and len(fields) == 1:
            expiry[fields[0]] = timedelta(seconds=float(seconds))
    return expiry
