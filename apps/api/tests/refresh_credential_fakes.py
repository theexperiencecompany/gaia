"""In-memory stand-in for the Redis cache that holds a rotation's lost-response retry record."""

from app.services.refresh_credential import RotatedCredential


class RotationRetryCache:
    def __init__(self) -> None:
        self.store: dict[str, RotatedCredential] = {}
        self.ttls: dict[str, int] = {}

    async def get(self, key: str, model: type[RotatedCredential]) -> RotatedCredential | None:
        stored = self.store.get(key)
        return None if stored is None else model.model_validate_json(stored.model_dump_json())

    async def set(self, key: str, value: RotatedCredential, ttl: int) -> None:
        self.store[key] = value
        self.ttls[key] = ttl
