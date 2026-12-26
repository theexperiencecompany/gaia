"""What the news migration decides: whoever turned tips off before news had a switch gets no news."""

import json

import asyncpg
from tests.helpers import database_at_revision, migrate_database

BEFORE, REVISION = "0041_user_mascots", "0042_news_topic"

#: Stored choices -> what the migration must leave.
CHOICES: dict[str | None, dict[str, bool] | None] = {
    None: None,
    '{"tips": true}': {"tips": True},
    '{"updates": false}': {"updates": False},
    '{"tips": false}': {"tips": False, "news": False},
    '{"tips": false, "updates": true}': {"tips": False, "updates": True, "news": False},
}


async def test_only_people_who_turned_tips_off_start_without_news() -> None:
    async with database_at_revision("newstopic", BEFORE) as url:
        db = await asyncpg.connect(url)
        for number, stored in enumerate(CHOICES):
            await db.execute(
                "INSERT INTO users (id, email, email_topic_prefs)"
                " VALUES ($1, $1 || '@example.com', $2::jsonb)",
                f"{number:024x}",
                stored,
            )
        await migrate_database(url, REVISION)
        rows = await db.fetch("SELECT email_topic_prefs FROM users ORDER BY id")
        await db.close()

    kept = [row["email_topic_prefs"] and json.loads(row["email_topic_prefs"]) for row in rows]
    assert kept == list(CHOICES.values())
