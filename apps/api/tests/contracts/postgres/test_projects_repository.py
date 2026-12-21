"""ProjectsRepository on real Postgres and Redis: a user's projects, the Inbox, and their todo counts."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.errors import RepositoryError
from app.db.repositories.projects import ProjectsRepository
from app.models.todo_models import ProjectDocument, ProjectUpdate, ProjectWithCount

OWNER = "6812f0b3c9a14e2b7d5a9b01"
OTHER = "6812f0b3c9a14e2b7d5a9b02"

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser) -> ProjectsRepository:
    await make_user(OWNER)
    await make_user(OTHER)
    return ProjectsRepository()


def _project(name: str = "Work", user_id: str = OWNER, **overrides: object) -> ProjectDocument:
    return ProjectDocument.model_validate({"user_id": user_id, "name": name, **overrides})


async def _insert_todo(
    engine: AsyncEngine, todo_id: str, user_id: str, project_id: str | None
) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO todos (id, user_id, title, project_id)"
                " VALUES (:id, :user_id, 'task', :project_id)"
            ),
            {"id": todo_id, "user_id": user_id, "project_id": project_id},
        )


class TestProjectsCrud:
    async def test_create_stores_exactly_the_project_and_get_reads_it_back(self, repo):
        before = datetime.now(UTC)

        created = await repo.create(_project("Work", description="d", color="#fff"))

        assert len(created.id) == 24
        assert (created.user_id, created.name, created.description, created.color) == (
            OWNER,
            "Work",
            "d",
            "#fff",
        )
        assert created.is_default is False
        assert created.created_at is not None and created.updated_at is not None
        assert before <= created.created_at <= datetime.now(UTC)
        assert await repo.get(created.id, user_id=OWNER) == created

    async def test_another_user_can_neither_read_update_nor_delete_a_project(self, repo):
        created = await repo.create(_project())

        assert await repo.get(created.id, user_id=OTHER) is None
        assert await repo.update(created.id, user_id=OTHER, update=ProjectUpdate(name="x")) is None
        assert await repo.delete(created.id, user_id=OTHER) is False
        assert await repo.get(created.id, user_id=OWNER) == created

    async def test_update_sets_only_the_given_fields(self, repo):
        created = await repo.create(_project("Work", description="keep"))

        updated = await repo.update(created.id, user_id=OWNER, update=ProjectUpdate(name="Home"))

        assert updated is not None
        assert (updated.name, updated.description) == ("Home", "keep")
        assert await repo.get(created.id, user_id=OWNER) == updated


class TestInbox:
    async def test_get_default_inbox_is_none_until_get_or_create_makes_one(self, repo):
        assert await repo.get_default_inbox(OWNER) is None

        created = await repo.get_or_create_inbox(OWNER)

        assert (created.name, created.is_default, created.color) == ("Inbox", True, "#6B7280")
        assert created.description == "Default project for new todos"
        assert await repo.get_default_inbox(OWNER) == created

    async def test_get_or_create_inbox_is_idempotent_and_per_user(self, repo):
        first = await repo.get_or_create_inbox(OWNER)
        second = await repo.get_or_create_inbox(OWNER)
        others = await repo.get_or_create_inbox(OTHER)

        assert second.id == first.id
        assert others.id != first.id
        assert await repo.count_for_user(OWNER) == 1

    @pytest.mark.regression
    async def test_concurrent_first_asks_share_one_inbox(self, repo):
        """40 prod accounts held two or more Inboxes: first asks racing past the read each created one."""
        inboxes = await asyncio.gather(*(repo.get_or_create_inbox(OWNER) for _ in range(6)))

        assert {inbox.id for inbox in inboxes} == {inboxes[0].id}
        assert await repo.count_for_user(OWNER) == 1

    async def test_an_inbox_that_conflicts_yet_cannot_be_read_back_is_an_error(
        self, repo, monkeypatch
    ):
        await repo.get_or_create_inbox(OWNER)
        monkeypatch.setattr(repo, "get_default_inbox", AsyncMock(return_value=None))

        with pytest.raises(
            RepositoryError, match="^projects: the inbox insert conflicted, yet no inbox exists$"
        ):
            await repo.get_or_create_inbox(OWNER)

    async def test_a_plain_project_is_not_the_inbox(self, repo):
        await repo.create(_project("Work"))

        assert await repo.get_default_inbox(OWNER) is None


class TestListWithCounts:
    async def test_each_project_counts_its_own_todos_newest_project_first(self, repo, pg_engine):
        older = await repo.create(_project("A", created_at=datetime(2026, 1, 1, tzinfo=UTC)))
        newer = await repo.create(_project("B", created_at=datetime(2026, 2, 1, tzinfo=UTC)))
        await repo.create(_project("C", user_id=OTHER))
        await _insert_todo(pg_engine, "6812f0b3c9a14e2b7d5a9c01", OWNER, older.id)
        await _insert_todo(pg_engine, "6812f0b3c9a14e2b7d5a9c02", OWNER, older.id)
        await _insert_todo(pg_engine, "6812f0b3c9a14e2b7d5a9c03", OWNER, None)

        listed = await repo.list_with_counts(user_id=OWNER)

        assert listed == [
            ProjectWithCount(**newer.model_dump(), todo_count=0),
            ProjectWithCount(**older.model_dump(), todo_count=2),
        ]

    async def test_a_user_with_no_projects_lists_none(self, repo):
        await repo.create(_project(user_id=OTHER))

        assert await repo.list_with_counts(user_id=OWNER) == []


class TestProjectDeletes:
    async def test_delete_all_for_user_is_scoped(self, repo):
        await repo.create(_project("p1"))
        await repo.create(_project("p2"))
        kept = await repo.create(_project("p3", user_id=OTHER))

        assert await repo.delete_all_for_user(OWNER) == 2
        assert await repo.list_for_user(OWNER) == []
        assert await repo.get(kept.id, user_id=OTHER) == kept

    async def test_deleting_a_project_still_holding_todos_leaves_them_in_no_project(
        self, repo, pg_engine
    ):
        project = await repo.create(_project())
        await _insert_todo(pg_engine, "6812f0b3c9a14e2b7d5a9c04", OWNER, project.id)

        await repo.delete(project.id, user_id=OWNER)

        assert await repo.get(project.id, user_id=OWNER) is None
        async with pg_engine.connect() as connection:
            kept = await connection.execute(text("SELECT project_id FROM todos"))
        assert kept.scalar_one() is None
