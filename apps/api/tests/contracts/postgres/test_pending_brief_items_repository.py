"""PendingBriefItemsRepository on real Postgres: held results, read oldest first, cleared by id."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation

from app.constants.briefing import BriefItemSource
from app.db.repositories.pending_brief_items import PendingBriefItemsRepository
from app.models.brief_models import PendingBriefItemDocument

_START = datetime(2026, 10, 14, 7, 0, tzinfo=UTC)
OWNER = "6812f0b3c9a14e2b7d5a9201"
SOMEONE_ELSE = "6812f0b3c9a14e2b7d5a9202"
CONVERSATION_ID = "conv-1"
SOMEONE_ELSES_CONVERSATION = "conv-2"


def _item(user_id: str, minutes: int, text: str) -> PendingBriefItemDocument:
    conversation_id = CONVERSATION_ID if user_id == OWNER else SOMEONE_ELSES_CONVERSATION
    return PendingBriefItemDocument(
        user_id=user_id,
        source=BriefItemSource.WORKFLOW,
        source_id="wf-1",
        source_title="Morning digest",
        conversation_id=conversation_id,
        text=text,
        created_at=_START + timedelta(minutes=minutes),
    )


@pytest.fixture
async def repo(make_user: MakeUser, pg_engine: AsyncEngine) -> PendingBriefItemsRepository:
    for user_id in (OWNER, SOMEONE_ELSE):
        await make_user(user_id)
    await ensure_postgres_conversation(pg_engine, CONVERSATION_ID, OWNER)
    await ensure_postgres_conversation(pg_engine, SOMEONE_ELSES_CONVERSATION, SOMEONE_ELSE)
    return PendingBriefItemsRepository()


class TestPendingBriefItems:
    async def test_an_item_reads_back_as_it_was_held(self, repo):
        held = _item(OWNER, 0, "the digest")
        stored = await repo.create(held)

        assert stored == held.model_copy(update={"id": stored.id})
        assert await repo.get(stored.id, user_id=OWNER) == stored

    async def test_the_brief_reads_a_users_items_oldest_first(self, repo):
        await repo.create(_item(OWNER, 5, "later"))
        await repo.create(_item(OWNER, 0, "earlier"))
        await repo.create(_item(SOMEONE_ELSE, 1, "not yours"))

        items = await repo.list_for_user(OWNER, sort=[("created_at", 1)])

        assert [i.text for i in items] == ["earlier", "later"]

    async def test_consume_clears_only_the_carried_items_of_that_user(self, repo):
        carried = await repo.create(_item(OWNER, 0, "carried"))
        waiting = await repo.create(_item(OWNER, 1, "waiting"))
        theirs = await repo.create(_item(SOMEONE_ELSE, 2, "theirs"))

        assert await repo.consume(OWNER, [carried.id, theirs.id]) == 1

        assert [i.id for i in await repo.list_for_user(OWNER)] == [waiting.id]
        assert [i.id for i in await repo.list_for_user(SOMEONE_ELSE)] == [theirs.id]

    async def test_consuming_nothing_clears_nothing(self, repo):
        await repo.create(_item(OWNER, 0, "kept"))

        assert await repo.consume(OWNER, []) == 0
        assert len(await repo.list_for_user(OWNER)) == 1
