"""What migration 0034 repairs: holo card phrases saved as the Python repr of model output."""

from __future__ import annotations

from collections.abc import AsyncIterator

import asyncpg
import pytest
from tests.helpers import database_at_revision, migrate_database

BEFORE, REVISION = "0033_outbox_email_effect", "0034_repair_profile_phrases"


def _saved_as_repr(phrase: str) -> str:
    """Return phrase as the damaged rows hold it: the repr of the model's content blocks."""
    return str([{"type": "text", "text": phrase, "extras": {"signature": "c2ln"}, "index": 0}])


#: Stored value -> what the repair must leave.
DAMAGED = {
    _saved_as_repr("Quiet Thunder"): "Quiet Thunder",
    _saved_as_repr("The Night's Architect"): "The Night's Architect",
    _saved_as_repr('The "Maybe" Engineer'): 'The "Maybe" Engineer',
    _saved_as_repr("Both ' and \" at once"): "Both ' and \" at once",
    _saved_as_repr(
        "Back\\slash and\ttab, caf\u00e9 \u2603"
    ): "Back\\slash and\ttab, caf\u00e9 \u2603",
    _saved_as_repr(' "Velvet Rebel"\n'): "Velvet Rebel",
}
UNTOUCHED = [
    "Curious Builder",
    "[Quiet] Thunder",
    "",
    None,
    str([{"type": "text", "text": "two keys only"}]),
    str([{"type": "image", "text": "x", "extras": {}, "index": 0}]),
    str([{"type": "text", "text": 1, "extras": {}, "index": 0}]),
    _saved_as_repr("one")[:-1] + ", " + _saved_as_repr("two")[1:],
]


class Phrases:
    """A database as it stands the moment before the migration."""

    def __init__(self, url: str, db: asyncpg.Connection) -> None:
        self.url, self.db = url, db

    async def store(self, *phrases: str | None) -> None:
        for number, phrase in enumerate(phrases):
            user_id = f"{number:024x}"
            await self.db.execute(
                "INSERT INTO users (id, email) VALUES ($1, $1 || '@example.com')", user_id
            )
            await self.db.execute(
                "INSERT INTO user_onboarding"
                " (user_id, personality_phrase, overlay_color, overlay_opacity)"
                " VALUES ($1, $2, 'rgba(0,0,0,0)', 40)",
                user_id,
                phrase,
            )

    async def stored(self) -> list[str | None]:
        rows = await self.db.fetch(
            "SELECT personality_phrase FROM user_onboarding ORDER BY user_id"
        )
        return [row["personality_phrase"] for row in rows]


@pytest.fixture
async def phrases() -> AsyncIterator[Phrases]:
    async with database_at_revision("profilephrase", BEFORE) as url:
        db = await asyncpg.connect(url)
        yield Phrases(url, db)
        await db.close()


async def test_only_damaged_phrases_are_repaired_however_often_it_runs(phrases: Phrases) -> None:
    await phrases.store(*DAMAGED, *UNTOUCHED)
    repaired = [*DAMAGED.values(), *UNTOUCHED]

    await migrate_database(phrases.url, REVISION)
    assert await phrases.stored() == repaired

    await migrate_database(phrases.url, BEFORE, down=True)
    await migrate_database(phrases.url, REVISION)
    assert await phrases.stored() == repaired


async def test_an_unreadable_value_stops_the_migration_and_changes_nothing(
    phrases: Phrases,
) -> None:
    damaged, unreadable = _saved_as_repr("Quiet Thunder"), "[{'type': 'text', 'text': 'cut off"
    await phrases.store(damaged, unreadable)

    with pytest.raises(ValueError, match=f"{1:024x}"):
        await migrate_database(phrases.url, REVISION)

    assert await phrases.stored() == [damaged, unreadable]
