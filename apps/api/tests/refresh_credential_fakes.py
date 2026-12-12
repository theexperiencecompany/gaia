"""Doubles for the hosts of a rotating refresh credential: the retry cache and a skewed clock."""

from datetime import UTC, datetime, timedelta, tzinfo

from app.services.refresh_credential import RotatedCredential

NOON_UTC = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


class ClockAtUtcPlusThree:
    """A host three hours east of UTC: a naive reading is local, whatever the test machine's zone."""

    @staticmethod
    def now(tz: tzinfo | None = None) -> datetime:
        if tz is None:
            return (NOON_UTC + timedelta(hours=3)).replace(tzinfo=None)
        return NOON_UTC.astimezone(tz)

    @staticmethod
    def fromtimestamp(timestamp: float, tz: tzinfo | None = None) -> datetime:
        instant = datetime.fromtimestamp(timestamp, UTC)
        if tz is None:
            return (instant + timedelta(hours=3)).replace(tzinfo=None)
        return instant.astimezone(tz)


class RotationRetryCache:
    def __init__(self) -> None:
        self.store: dict[str, RotatedCredential] = {}
        self.ttls: dict[str, int] = {}

    async def get(self, key: str, model: type[RotatedCredential]) -> RotatedCredential | None:
        stored = self.store.get(key)
        return None if stored is None else model.model_validate_json(stored.model_dump_json())

    async def set(self, key: str, value: RotatedCredential, ttl: int) -> bool:
        self.store[key] = value
        self.ttls[key] = ttl
        return True
