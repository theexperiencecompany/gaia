"""Columns that name another row are keys, and a derived flag is computed by the database."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser

from shared.py.ids import new_object_id

USER = "6812f0b3c9a14e2b7d5a9f01"
INTEGRATION = "linear"


async def _execute(engine: AsyncEngine, sql: str, **params: object) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(sql), params)


async def _scalar(engine: AsyncEngine, sql: str, **params: object) -> object:
    async with engine.connect() as connection:
        return (await connection.execute(text(sql), params)).scalar_one()


async def _scout(engine: AsyncEngine, integration_id: str) -> str:
    scout_id = new_object_id()
    await _execute(
        engine,
        "INSERT INTO scouts (id, user_id, integration_id, status, tool_fingerprint, learned_at)"
        " VALUES (:id, :user, :integration, 'watching', 'fp', now())",
        id=scout_id,
        user=USER,
        integration=integration_id,
    )
    return scout_id


async def _recipe(engine: AsyncEngine, integration_id: str) -> str:
    recipe_id = new_object_id()
    await _execute(
        engine,
        "INSERT INTO scout_recipes (id, integration_id, tool_fingerprint, learned_at)"
        " VALUES (:id, :integration, 'fp', now())",
        id=recipe_id,
        integration=integration_id,
    )
    return recipe_id


async def _remembered(engine: AsyncEngine, integration_id: str | None, external_id: str) -> None:
    await _execute(
        engine,
        "INSERT INTO signal_memory (id, user_id, integration_id, external_id, first_seen, last_seen)"
        " VALUES (:id, :user, :integration, :external, now(), now())",
        id=new_object_id(),
        user=USER,
        integration=integration_id,
        external=external_id,
    )


@pytest.fixture(autouse=True)
async def owner(make_user: MakeUser, make_integration: MakeIntegration) -> None:
    await make_user(USER)
    await make_integration(INTEGRATION)


class TestIntegrationReferences:
    async def test_a_scout_cannot_watch_an_integration_that_does_not_exist(
        self, pg_engine: AsyncEngine
    ) -> None:
        with pytest.raises(IntegrityError, match="scouts_integration_id_fkey"):
            await _scout(pg_engine, "no_such_integration")

    async def test_a_recipe_cannot_belong_to_an_integration_that_does_not_exist(
        self, pg_engine: AsyncEngine
    ) -> None:
        with pytest.raises(IntegrityError, match="scout_recipes_integration_id_fkey"):
            await _recipe(pg_engine, "no_such_integration")

    async def test_removing_an_integration_removes_what_was_learned_about_it(
        self, pg_engine: AsyncEngine
    ) -> None:
        await _scout(pg_engine, INTEGRATION)
        await _recipe(pg_engine, INTEGRATION)
        await _remembered(pg_engine, INTEGRATION, "LIN-1")

        await _execute(
            pg_engine, "DELETE FROM integrations WHERE integration_id = :id", id=INTEGRATION
        )

        left = await _scalar(
            pg_engine,
            "SELECT (SELECT count(*) FROM scouts) + (SELECT count(*) FROM scout_recipes)"
            " + (SELECT count(*) FROM signal_memory)",
        )
        assert left == 0

    async def test_a_signal_cannot_be_remembered_under_an_integration_that_does_not_exist(
        self, pg_engine: AsyncEngine
    ) -> None:
        with pytest.raises(IntegrityError, match="signal_memory_integration_id_fkey"):
            await _remembered(pg_engine, "no_such_integration", "LIN-1")


class TestSignalMemoryOfGaiasOwnItems:
    async def test_gaias_own_item_is_remembered_under_no_integration(
        self, pg_engine: AsyncEngine
    ) -> None:
        await _remembered(pg_engine, None, "todo:t1")

        assert await _scalar(pg_engine, "SELECT count(*) FROM signal_memory") == 1

    async def test_the_same_own_item_cannot_be_remembered_twice(
        self, pg_engine: AsyncEngine
    ) -> None:
        """NULL integration ids must still collide, or each brief would add a second memory."""
        await _remembered(pg_engine, None, "todo:t1")

        with pytest.raises(
            IntegrityError, match="signal_memory_user_id_integration_id_external_id_key"
        ):
            await _remembered(pg_engine, None, "todo:t1")


class TestMemoryLineage:
    async def test_deleting_a_memory_clears_the_pointers_to_it_and_keeps_the_rest(
        self, pg_engine: AsyncEngine
    ) -> None:
        parent, child = str(uuid4()), str(uuid4())
        insert = (
            "INSERT INTO memories (id, user_id, kind, content, category_path, mentioned_at, version, is_latest, is_forgotten, source_type, importance, created_at, parent_id, root_id)"
            " VALUES (CAST(:id AS uuid), :user, 'fact', 'c', 'p', now(), 1, true, false, 'manual', 0.5, now(), CAST(:parent AS uuid), CAST(:parent AS uuid))"
        )
        await _execute(
            pg_engine,
            "INSERT INTO memories (id, user_id, kind, content, category_path, mentioned_at, version, is_latest, is_forgotten, source_type, importance, created_at)"
            " VALUES (CAST(:id AS uuid), :user, 'fact', 'c', 'p', now(), 1, true, false, 'manual', 0.5, now())",
            id=parent,
            user=USER,
        )
        await _execute(pg_engine, insert, id=child, user=USER, parent=parent)

        await _execute(pg_engine, "DELETE FROM memories WHERE id = CAST(:id AS uuid)", id=parent)

        assert await _scalar(
            pg_engine,
            "SELECT parent_id IS NULL AND root_id IS NULL FROM memories WHERE id = CAST(:id AS uuid)",
            id=child,
        )


class TestTodoDeletion:
    async def test_deleting_a_todo_deletes_its_conversation_and_its_workflow(
        self, pg_engine: AsyncEngine
    ) -> None:
        """Regression: the old SET NULL left both behind, still pointing at nothing."""
        todo = new_object_id()
        await _execute(
            pg_engine,
            "INSERT INTO todos (id, user_id, title, created_at) VALUES (:id, :user, 't', now())",
            id=todo,
            user=USER,
        )
        await _execute(
            pg_engine,
            "INSERT INTO conversations (user_id, conversation_id, source, todo_id, created_at)"
            " VALUES (:user, 'conv-1', 'web', :todo, now())",
            user=USER,
            todo=todo,
        )
        await _execute(
            pg_engine,
            "INSERT INTO workflows (id, user_id, title, trigger_type, delivery, source_todo_id, created_at)"
            " VALUES (:id, :user, 'wf', 'manual', 'now', :todo, now())",
            id=new_object_id(),
            user=USER,
            todo=todo,
        )

        await _execute(pg_engine, "DELETE FROM todos WHERE id = :id", id=todo)

        assert await _scalar(pg_engine, "SELECT count(*) FROM conversations") == 0
        assert await _scalar(pg_engine, "SELECT count(*) FROM workflows") == 0


class TestGeneratedFlags:
    async def test_a_workflow_is_a_todo_workflow_exactly_when_it_has_a_source_todo(
        self, pg_engine: AsyncEngine
    ) -> None:
        todo, with_todo, without = new_object_id(), new_object_id(), new_object_id()
        await _execute(
            pg_engine,
            "INSERT INTO todos (id, user_id, title, created_at) VALUES (:id, :user, 't', now())",
            id=todo,
            user=USER,
        )
        insert = (
            "INSERT INTO workflows (id, user_id, title, trigger_type, delivery, source_todo_id, created_at)"
            " VALUES (:id, :user, 'wf', 'manual', 'now', :todo, now())"
        )
        await _execute(pg_engine, insert, id=with_todo, user=USER, todo=todo)
        await _execute(pg_engine, insert, id=without, user=USER, todo=None)

        flags = {
            workflow_id: await _scalar(
                pg_engine, "SELECT is_todo_workflow FROM workflows WHERE id = :id", id=workflow_id
            )
            for workflow_id in (with_todo, without)
        }

        assert flags == {with_todo: True, without: False}

    async def test_a_short_link_is_revoked_exactly_when_it_has_a_reason(
        self, pg_engine: AsyncEngine
    ) -> None:
        insert = (
            "INSERT INTO short_links (user_id, slug, target_type, target_id, created_at, revoked_reason)"
            " VALUES (:user, :slug, 'todo_deliverable', 'c1', now(), :reason)"
        )
        await _execute(pg_engine, insert, user=USER, slug="live", reason=None)
        await _execute(pg_engine, insert, user=USER, slug="gone", reason="takedown")

        states = {
            slug: await _scalar(
                pg_engine, "SELECT revoked FROM short_links WHERE slug = :slug", slug=slug
            )
            for slug in ("live", "gone")
        }

        assert states == {"live": False, "gone": True}
