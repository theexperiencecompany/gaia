"""One live memory per chain: until August 2026 a fuller restatement left the old one live too."""

import uuid

import asyncpg
import pytest
from tests.helpers import database_at_revision, migrate_database

BEFORE, REVISION = "0048_experience_cap", "0049_one_live_memory_per_chain"
USER = "507f1f77bcf86cd799439011"
_MEMORY = (
    "INSERT INTO memories (id, user_id, kind, content, category_path, importance, version,"
    " is_latest, is_forgotten, parent_id, relation_type, mentioned_at, source_type, shelf_life)"
    " VALUES ($1, $2, 'fact', $3, 'life', 0.5, 1, $4, false, $5, $6, now(), 'manual', 'durable')"
)


@pytest.mark.regression
async def test_a_memory_left_live_beside_its_restatement_can_be_updated_again() -> None:
    live, restated, retired, successor = (uuid.uuid4() for _ in range(4))
    async with database_at_revision("onelive", BEFORE) as url:
        db = await asyncpg.connect(url)
        await db.execute("INSERT INTO users (id, email) VALUES ($1, 'maya@example.com')", USER)
        await db.execute(_MEMORY, live, USER, "works at Acme", True, None, None)
        await db.execute(_MEMORY, restated, USER, "leads Acme platform", True, live, "extends")
        await db.execute(_MEMORY, retired, USER, "lives in Porto", False, None, None)
        await db.execute(_MEMORY, successor, USER, "lives in Lisbon", True, retired, "updates")
        update = (_MEMORY, uuid.uuid4(), USER, "left Acme", True, live, "updates")
        with pytest.raises(asyncpg.UniqueViolationError):
            await db.execute(*update)

        await migrate_database(url, REVISION)

        await db.execute(*update)
        chains = await db.fetch("SELECT id, parent_id, relation_type, is_latest FROM memories")
        await db.close()

    left = {row["id"]: tuple(row)[1:] for row in chains}
    assert left[restated] == (None, None, True)
    assert left[successor] == (retired, "updates", True)
