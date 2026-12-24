"""What migration 0033 does with voices saved before ElevenLabs retired them."""

from __future__ import annotations

from collections.abc import AsyncIterator
from urllib.parse import urlsplit, urlunsplit

from alembic import command
from alembic.script import ScriptDirectory
import asyncpg
import pytest
from sqlalchemy import Connection
from sqlalchemy.pool import NullPool
from tests.helpers import present, worker_database_url

from app.constants.voices import VOICE_IDS
from app.db.postgresql import create_postgres_engine
from app.db.schema_migrations import CONNECTION_ATTRIBUTE, alembic_config

BEFORE, REVISION = "0032_push_token_phone_index", "0033_retiring_voices"
JESSICA, JADE = "cgSgspJ2msm6clMCkdW9", "g7LVvkPWALzPxOQbF6OE"
RACHEL, SARAH, TALIA = "21m00Tcm4TlvDq8ikWAM", "EXAVITQu4vr4xnSDxMaL", "OZ0L6eISlOejga3XjDFt"
LIBRARY = "weA4Q36twV5kwSaTEL0Q"


async def _migrate(url: str, revision: str) -> None:
    def run(connection: Connection) -> None:
        config = alembic_config()
        config.attributes[CONNECTION_ATTRIBUTE] = connection
        command.upgrade(config, revision)

    engine = create_postgres_engine(url, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.run_sync(run)
    await engine.dispose()


class Before:
    """A database as it stands the moment before the migration."""

    def __init__(self, url: str, db: asyncpg.Connection) -> None:
        self.url, self.db = url, db

    async def user(self, user_id: str, selected: str | None, starred: list[str] | None) -> None:
        await self.db.execute(
            "INSERT INTO users (id, email, selected_voice_id, starred_voice_ids)"
            " VALUES ($1, $1 || '@example.com', $2, $3)",
            user_id,
            selected,
            starred,
        )

    async def voices(self) -> dict[str, tuple[str | None, list[str] | None]]:
        await _migrate(self.url, REVISION)
        rows = await self.db.fetch("SELECT id, selected_voice_id, starred_voice_ids FROM users")
        return {r["id"]: (r["selected_voice_id"], r["starred_voice_ids"]) for r in rows}


@pytest.fixture
async def before() -> AsyncIterator[Before]:
    url = worker_database_url("retiringvoices")
    parts = urlsplit(url)
    name = parts.path.lstrip("/")
    admin = await asyncpg.connect(urlunsplit(parts._replace(path="/postgres")))
    await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    await admin.execute(f'CREATE DATABASE "{name}"')
    await _migrate(url, BEFORE)
    db = await asyncpg.connect(url)
    yield Before(url, db)
    await db.close()
    await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    await admin.close()


async def test_saved_picks_and_stars_move_to_the_replacements(before: Before) -> None:
    picker, library, fresh, emptied = (c * 24 for c in "abcd")
    # Rachel and Sarah both become Talia, so her star must appear once, where the first was.
    await before.user(picker, JESSICA, [RACHEL, LIBRARY, SARAH, JESSICA])
    await before.user(library, LIBRARY, [LIBRARY])
    await before.user(fresh, None, None)
    await before.user(emptied, RACHEL, [])

    assert await before.voices() == {
        picker: (JADE, [TALIA, LIBRARY, JADE]),
        library: (LIBRARY, [LIBRARY]),
        fresh: (None, None),
        emptied: (TALIA, []),
    }


def test_every_retired_voice_moves_to_one_the_catalog_offers() -> None:
    scripts = ScriptDirectory.from_config(alembic_config())
    replacements: dict[str, str] = present(scripts.get_revision(REVISION)).module.REPLACEMENTS

    assert set(replacements.values()) == VOICE_IDS
    assert not set(replacements) & VOICE_IDS
