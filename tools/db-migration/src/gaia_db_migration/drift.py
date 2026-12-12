"""Tell a rehearsal's live drift from a copy bug: whether a row says it changed after the catch-up read.

Prod keeps writing while a rehearsal runs, so verify after a catch-up meets rows written after
the instant the catch-up read (its --record-since). A row is drift only when one of its own
stamps falls wholly after that instant's second; every other difference stays a failure. The
cutover window freezes writes, so its verify is never given an instant.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from bson import ObjectId, Timestamp

from gaia_db_migration.normalise import parse_iso
from gaia_db_migration.spec import Quarantined
from shared.py.ids import is_object_id, object_id_time

#: The fields each writer sets to the time of its write; last_active_at, last_seen and a
#: sandbox's last_used_at (every sandbox write sets it) move alone.
STAMPS = (
    "created_at",
    "updated_at",
    "createdAt",
    "updatedAt",
    "last_active_at",
    "last_seen",
    "last_used_at",
)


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


def stamps(row: Mapping[str, object]) -> Iterator[datetime]:
    """Yield every write time a document or row carries: its stamp fields and its ObjectId's second."""
    for name in STAMPS:
        yield from instants(row.get(name), name)
    identifier = row.get("_id", row.get("id"))
    if isinstance(identifier, ObjectId):
        yield identifier.generation_time
    elif isinstance(identifier, str) and is_object_id(identifier):
        yield object_id_time(identifier)


def instants(value: object, name: str) -> Iterator[datetime]:
    """Yield value as an aware instant when it is a timestamp or its ISO text; nothing otherwise."""
    if isinstance(value, str):
        try:
            value = parse_iso(value, name)
        except Quarantined:
            return
    if isinstance(value, datetime):
        yield value if value.tzinfo is not None else value.replace(tzinfo=UTC)
