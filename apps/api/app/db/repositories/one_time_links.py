"""One-time link codes in Redis: each kind under its own prefix, until spent or expired."""

from typing import TypeVar

from pydantic import BaseModel

from app.constants.one_time_links import OneTimeLinkKind
from app.db.redis import get_and_delete_cache, get_cache, set_cache

B = TypeVar("B", bound=BaseModel)


def _key(kind: OneTimeLinkKind, code: str) -> str:
    return f"{kind.value}:{code}"


class OneTimeLinkRepository:
    async def save(self, kind: OneTimeLinkKind, code: str, binding: BaseModel, ttl: int) -> bool:
        return await set_cache(_key(kind, code), binding, ttl=ttl, model=type(binding))

    async def peek(self, kind: OneTimeLinkKind, code: str, model: type[B]) -> B | None:
        return await get_cache(_key(kind, code), model)

    async def spend(self, kind: OneTimeLinkKind, code: str, model: type[B]) -> B | None:
        """Read and delete in one step (GETDEL), so a code opens at most once."""
        return await get_and_delete_cache(_key(kind, code), model)


one_time_link_repository = OneTimeLinkRepository()
