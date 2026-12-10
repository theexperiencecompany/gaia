"""Verify compares a source document with what Postgres stored for it."""

from typing import cast

from gaia_db_migration.verify import Verdict, constraints_left_not_valid, differing_paths
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.schema_migrations import NotValidConstraint


def test_a_nul_stored_as_its_stand_in_is_no_difference() -> None:
    source = {"output": ["PK\x00\x03 zip"]}
    stored = {"output": ["PK�\x03 zip"]}

    assert list(differing_paths(source, stored)) == []


def test_a_changed_string_beside_a_nul_is_still_a_difference() -> None:
    source = {"output": "PK\x00\x03 zip"}
    stored = {"output": "PK�\x03 tar"}

    assert list(differing_paths(source, stored)) == ["output"]


class _Connection:
    def __init__(self, found: list[NotValidConstraint]) -> None:
        self.found = found

    async def run_sync(self, _fn: object) -> list[NotValidConstraint]:
        return self.found


async def test_a_constraint_left_not_valid_is_named() -> None:
    verdict = Verdict()
    left = NotValidConstraint("todos", "todos_user_id_fkey", "ALTER TABLE todos VALIDATE …")

    await constraints_left_not_valid(cast(AsyncConnection, _Connection([left])), verdict)

    assert verdict.not_valid == ["todos.todos_user_id_fkey: NOT VALID"]
