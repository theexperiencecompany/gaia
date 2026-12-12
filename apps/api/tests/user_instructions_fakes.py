"""An in-memory user_instructions store, so the real service and tools run hermetically.

Kept apart from tests/factories.py (imported by every unit conftest) for the same
reason as browser_factories.py: only the suites that touch instructions import it.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.db.repositories.user_instructions import user_instructions_repository
from app.models.user_instructions_models import (
    InstructionsEditor,
    UserInstructionsDocument,
    scope_integration_id,
)
from shared.py.ids import new_object_id

Row = dict[str, object]


class FakeInstructionsStore:
    """Holds one row per (user_id, integration_id) and applies the repository's revision guard."""

    def __init__(self) -> None:
        self.docs: list[Row] = []

    def _row(self, user_id: str, scope: str) -> Row | None:
        return next(
            (
                row
                for row in self.docs
                if row["user_id"] == user_id
                and row["integration_id"] == scope_integration_id(scope)
            ),
            None,
        )

    # async to match the awaited repository methods they replace.
    async def get_record(  # NOSONAR python:S7503
        self, user_id: str, scope: str
    ) -> UserInstructionsDocument | None:
        row = self._row(user_id, scope)
        return None if row is None else UserInstructionsDocument.model_validate(row)

    async def all_nonempty(
        self, user_id: str
    ) -> list[UserInstructionsDocument]:  # NOSONAR python:S7503
        return [
            UserInstructionsDocument.model_validate(row)
            for row in self.docs
            if row["user_id"] == user_id and row["content"] != ""
        ]

    async def write(  # NOSONAR python:S7503
        self,
        user_id: str,
        scope: str,
        *,
        content: str,
        updated_by: InstructionsEditor,
        expected_revision: int | None,
    ) -> UserInstructionsDocument | None:
        row = self._row(user_id, scope)
        written: Row = {
            "content": content,
            "updated_by": updated_by.value,
            "updated_at": datetime.now(UTC),
        }
        if row is None:
            if expected_revision is not None and expected_revision > 0:
                return None
            row = {
                "id": new_object_id(),
                "user_id": user_id,
                "integration_id": scope_integration_id(scope),
                "revision": 1,
            }
            row.update(written)
            self.docs.append(row)
            return UserInstructionsDocument.model_validate(row)
        current = row["revision"]
        if expected_revision is not None and expected_revision != current:
            return None
        row.update(written)
        row["revision"] = int(str(current)) + 1
        return UserInstructionsDocument.model_validate(row)


def install_fake_instructions(monkeypatch: pytest.MonkeyPatch) -> FakeInstructionsStore:
    """Back the instructions repository with one in-memory store and switch the Redis cache off."""
    from app.db.redis import redis_cache

    monkeypatch.setattr(redis_cache, "redis", None)
    fake = FakeInstructionsStore()
    for method in ("get_record", "all_nonempty", "write"):
        monkeypatch.setattr(user_instructions_repository, method, getattr(fake, method))
    return fake


def new_user_id() -> str:
    """Return a real ObjectId-format id, since analytics attributes every save to the user's id."""
    return new_object_id()


# async to match the awaited check_user_has_integration coroutine they replace.
async def always_connected(*_args: object, **_kwargs: object) -> bool:  # NOSONAR python:S7503
    return True


async def never_connected(*_args: object, **_kwargs: object) -> bool:  # NOSONAR python:S7503
    return False
