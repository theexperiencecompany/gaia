"""A row that names a parent can only name one its own user owns, and the database says so."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.repositories.users import UserRepository
from app.models.user_models import UserDocument
from shared.py.ids import new_object_id

#: References whose child row's user is not its parent's: a shared recipe has no owner, and a
#: recipe failure names the user who failed it, not the recipe's learner.
NOT_OWNED = {("scouts", "recipe_id"), ("scout_recipe_failures", "recipe_id")}

_UNOWNED_REFERENCES = text(
    "SELECT c.conrelid::regclass::text, a.attname FROM pg_constraint c "
    "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1] "
    "WHERE c.contype = 'f' AND c.confrelid <> 'users'::regclass "
    "AND NOT EXISTS (SELECT 1 FROM pg_attribute u WHERE u.attrelid = c.conrelid "
    "  AND u.attname = 'user_id' AND u.attnum = ANY(c.conkey)) "
    "AND EXISTS (SELECT 1 FROM pg_attribute u WHERE u.attrelid = c.conrelid AND u.attname = 'user_id') "
    "AND EXISTS (SELECT 1 FROM pg_attribute u WHERE u.attrelid = c.confrelid AND u.attname = 'user_id')"
)

users = UserRepository()


async def _user_id() -> str:
    return (await users.create(UserDocument(email=f"{new_object_id()}@b.com", name="A"))).id


async def test_every_reference_between_two_owned_tables_carries_the_owner(
    pg_engine: AsyncEngine,
) -> None:
    async with pg_engine.connect() as connection:
        found = {(str(t), str(c)) for t, c in await connection.execute(_UNOWNED_REFERENCES)}

    assert found - NOT_OWNED == set()


async def test_a_todo_cannot_name_another_users_project(pg_engine: AsyncEngine) -> None:
    alice, bob = await _user_id(), await _user_id()
    project = new_object_id()
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO projects (id, user_id, name) VALUES (:id, :user, 'Inbox')"),
            {"id": project, "user": bob},
        )

    with pytest.raises(IntegrityError, match="todos_project_id_user_id_fkey"):
        async with pg_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO todos (id, user_id, title, project_id) "
                    "VALUES (:id, :user, 'Pay rent', :project)"
                ),
                {"id": new_object_id(), "user": alice, "project": project},
            )


async def test_deleting_a_referenced_parent_clears_only_the_reference(
    pg_engine: AsyncEngine,
) -> None:
    alice = await _user_id()
    workflow, todo = new_object_id(), new_object_id()
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO workflows (id, user_id, title, trigger_type, delivery, created_at) VALUES (:id, :user, 'Digest', 'manual', 'now', now())"
            ),
            {"id": workflow, "user": alice},
        )
        await connection.execute(
            text(
                "INSERT INTO todos (id, user_id, title, workflow_id) "
                "VALUES (:id, :user, 'Pay rent', :workflow)"
            ),
            {"id": todo, "user": alice, "workflow": workflow},
        )
        await connection.execute(text("DELETE FROM workflows WHERE id = :id"), {"id": workflow})
        row = (
            await connection.execute(
                text("SELECT user_id, workflow_id FROM todos WHERE id = :id"), {"id": todo}
            )
        ).one()

    assert (row.user_id, row.workflow_id) == (alice, None)
