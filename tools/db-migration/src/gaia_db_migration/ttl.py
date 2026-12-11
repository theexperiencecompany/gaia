"""The source's TTL indexes: a row the TTL monitor deleted once its expiry passed is expected to be gone.

Mongo's TTL monitor keeps deleting through the cutover's write freeze, so verify accepts a source
row as missing only when its own expiry (the TTL field plus the index's expireAfterSeconds) is at
or before the instant verify checks. The app's purge_expired cron applies the same rule to the
Postgres rows (app/db/retention.py), so the target drops them too.
"""

from collections.abc import Mapping
from datetime import datetime, timedelta
from types import MappingProxyType

from pymongo.database import Database

from gaia_db_migration.drift import instants
from gaia_db_migration.source import RawDocument

#: A TTL field's lifetime by field name: the source deletes a row once field + lifetime has passed.
Expiry = Mapping[str, timedelta]
NO_EXPIRY: Expiry = MappingProxyType({})


def ttl_expiry(source: Database[RawDocument], collection: str) -> dict[str, timedelta]:
    """Read the source collection's TTL indexes: each one-field index that expires its rows."""
    expiry: dict[str, timedelta] = {}
    for index in source[collection].list_indexes():
        seconds = index.get("expireAfterSeconds")
        fields = list(index["key"])
        if seconds is not None and len(fields) == 1:
            expiry[fields[0]] = timedelta(seconds=float(seconds))
    return expiry


def expired(row: Mapping[str, object], expiry: Expiry, at: datetime) -> bool:
    """Tell whether a row's own TTL expiry is at or before at."""
    return any(
        stamp + lifetime <= at
        for field, lifetime in expiry.items()
        for stamp in instants(row.get(field), field)
    )
