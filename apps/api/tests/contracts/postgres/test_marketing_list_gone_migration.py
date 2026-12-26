"""What migration 0045 keeps: every owed effect except the ones for the list that is gone."""

import asyncpg
import pytest
from tests.helpers import database_at_revision, migrate_database

BEFORE, REVISION = "0044_retiring_voices", "0045_marketing_list_gone"

#: Effect, payload, and whether the row outlives the migration.
OWED = [
    ("marketing_contact_removal", '{"user_id": "u"}', False),
    ("account_deletion", '{"task": "leave_marketing"}', False),
    ("account_deletion", '{"task": "tell_owner"}', True),
    ("email", '{"task": "leave_marketing"}', True),
]
_OWE = "INSERT INTO outbox (id, effect, key, payload) VALUES ($1, $2, $1, $3::jsonb)"


async def test_only_work_for_the_old_list_goes() -> None:
    async with database_at_revision("listgone", BEFORE) as url:
        db = await asyncpg.connect(url)
        for number, (effect, payload, _) in enumerate(OWED):
            await db.execute(_OWE, f"{number:024x}", effect, payload)
        await migrate_database(url, REVISION)
        left = await db.fetch("SELECT id FROM outbox ORDER BY id")
        with pytest.raises(asyncpg.CheckViolationError):
            await db.execute(_OWE, "f" * 24, "marketing_contact_removal", "{}")
        await db.close()

    assert [row["id"] for row in left] == [
        f"{number:024x}" for number, (_, _, stays) in enumerate(OWED) if stays
    ]
