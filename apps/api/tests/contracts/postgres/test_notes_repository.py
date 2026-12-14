"""NotesRepository on real Postgres and Redis: a user's notes, cached per user."""

from __future__ import annotations

from datetime import UTC, datetime
import re

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.notes import NotesRepository
from app.models.notes_models import NoteDocument, NoteSearchHit, NoteUpdate
from app.utils.errors import EmptyUpdateError

OWNER = "6812f0b3c9a14e2b7d5a9a01"
OTHER = "6812f0b3c9a14e2b7d5a9a02"

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser) -> NotesRepository:
    await make_user(OWNER)
    await make_user(OTHER)
    return NotesRepository()


def _note(plaintext: str = "hi", user_id: str = OWNER, **overrides: object) -> NoteDocument:
    return NoteDocument.model_validate(
        {"user_id": user_id, "content": f"<p>{plaintext}</p>", "plaintext": plaintext, **overrides}
    )


async def _insert_behind_the_repository(engine: AsyncEngine, note_id: str, user_id: str) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO notes (id, user_id, content, plaintext, created_at)"
                " VALUES (:id, :user_id, '<p>raw</p>', 'raw', now())"
            ),
            {"id": note_id, "user_id": user_id},
        )


class TestNotesCrud:
    async def test_create_stores_exactly_the_note_and_get_reads_it_back(self, repo):
        before = datetime.now(UTC)

        created = await repo.create(_note("buy milk"))

        assert len(created.id) == 24
        assert (created.user_id, created.content, created.plaintext) == (
            OWNER,
            "<p>buy milk</p>",
            "buy milk",
        )
        assert created.created_at is not None and created.updated_at is not None
        assert before <= created.created_at == created.updated_at <= datetime.now(UTC)
        assert await repo.get(created.id, user_id=OWNER) == created

    async def test_another_user_can_neither_read_update_nor_delete_a_note(self, repo):
        created = await repo.create(_note())

        assert await repo.get(created.id, user_id=OTHER) is None
        assert (
            await repo.update(created.id, user_id=OTHER, update=NoteUpdate(plaintext="x")) is None
        )
        assert await repo.delete(created.id, user_id=OTHER) is False
        assert await repo.get(created.id, user_id=OWNER) == created

    @pytest.mark.parametrize("note_id", ["", "not-an-id", "0" * 24])
    async def test_an_id_naming_no_note_reads_and_writes_nothing(self, repo, note_id: str):
        assert await repo.get(note_id, user_id=OWNER) is None
        assert await repo.update(note_id, user_id=OWNER, update=NoteUpdate(plaintext="x")) is None
        assert await repo.delete(note_id, user_id=OWNER) is False

    async def test_update_writes_only_the_set_fields(self, repo):
        created = await repo.create(_note("orig"))

        updated = await repo.update(created.id, user_id=OWNER, update=NoteUpdate(plaintext="new"))

        assert updated is not None
        assert (updated.content, updated.plaintext) == ("<p>orig</p>", "new")
        assert updated.created_at == created.created_at
        assert updated.updated_at is not None and created.updated_at is not None
        assert updated.updated_at > created.updated_at

    async def test_an_empty_update_is_refused(self, repo):
        created = await repo.create(_note())

        with pytest.raises(EmptyUpdateError):
            await repo.update(created.id, user_id=OWNER, update=NoteUpdate())

    async def test_delete_removes_the_note(self, repo):
        created = await repo.create(_note())

        assert await repo.delete(created.id, user_id=OWNER) is True
        assert await repo.get(created.id, user_id=OWNER) is None


class TestListNotes:
    async def test_lists_only_the_users_notes_oldest_first(self, repo):
        first = await repo.create(_note("a"))
        second = await repo.create(_note("b"))
        await repo.create(_note("c", user_id=OTHER))

        notes = await repo.list_notes(user_id=OWNER)

        assert [note.id for note in notes] == [first.id, second.id]
        assert [note.plaintext for note in notes] == ["a", "b"]

    async def test_notes_list_by_creation_time_whatever_order_they_were_stored_in(self, repo):
        recent = await repo.create(_note("recent", created_at=datetime(2026, 3, 2, tzinfo=UTC)))
        old = await repo.create(_note("old", created_at=datetime(2026, 3, 1, tzinfo=UTC)))

        notes = await repo.list_notes(user_id=OWNER)

        assert [note.id for note in notes] == [old.id, recent.id]

    async def test_a_cached_list_hides_a_row_written_behind_the_repository_until_the_next_write(
        self, repo, pg_engine
    ):
        await repo.create(_note("a"))
        assert len(await repo.list_notes(user_id=OWNER)) == 1

        await _insert_behind_the_repository(pg_engine, "6812f0b3c9a14e2b7d5a9aff", OWNER)
        assert len(await repo.list_notes(user_id=OWNER)) == 1

        await repo.create(_note("b"))
        assert [note.plaintext for note in await repo.list_notes(user_id=OWNER)] == [
            "a",
            "raw",
            "b",
        ]

    async def test_one_users_write_leaves_another_users_cached_list(self, repo, pg_engine):
        await repo.create(_note("mine"))
        await repo.create(_note("theirs", user_id=OTHER))
        assert len(await repo.list_notes(user_id=OTHER)) == 1
        await _insert_behind_the_repository(pg_engine, "6812f0b3c9a14e2b7d5a9afe", OTHER)

        await repo.create(_note("mine again"))

        assert len(await repo.list_notes(user_id=OTHER)) == 1

    async def test_get_reads_through_the_entity_cache(self, repo, redis: Redis):
        created = await repo.create(_note())
        key = repo.cache_policy.entity_key(OWNER, created.id)
        await redis.delete(key)

        assert await repo.get(created.id, user_id=OWNER) == created
        cached = await redis.get(key)
        assert cached is not None
        assert NoteDocument.model_validate_json(cached) == created


class TestSearchByPlaintext:
    async def test_matches_case_insensitively_within_the_users_notes_only(self, repo):
        budget = await repo.create(_note("the quarterly BUDGET report"))
        await repo.create(_note("lunch plans"))
        await repo.create(_note("budget too", user_id=OTHER))

        hits = await repo.search_by_plaintext(OWNER, pattern="budget")

        assert hits == [NoteSearchHit(id=budget.id, plaintext="the quarterly BUDGET report")]

    async def test_a_python_escaped_query_matches_its_special_characters_literally(self, repo):
        literal = await repo.create(_note("learn c++ (v2) today"))
        await repo.create(_note("learn cxx v2 today"))

        hits = await repo.search_by_plaintext(OWNER, pattern=re.escape("c++ (v2)"))

        assert [hit.id for hit in hits] == [literal.id]
