"""What migration 0044 does with voices saved before ElevenLabs retired them."""

from alembic.script import ScriptDirectory
import asyncpg
from tests.helpers import database_at_revision, migrate_database, present

from app.constants.voices import VOICE_IDS
from app.db.schema_migrations import alembic_config

BEFORE, REVISION = "0043_broadcasts", "0044_retiring_voices"
JESSICA, JADE = "cgSgspJ2msm6clMCkdW9", "g7LVvkPWALzPxOQbF6OE"
RACHEL, SARAH, TALIA = "21m00Tcm4TlvDq8ikWAM", "EXAVITQu4vr4xnSDxMaL", "OZ0L6eISlOejga3XjDFt"
LIBRARY = "weA4Q36twV5kwSaTEL0Q"

Voices = tuple[str | None, list[str] | None]

# Rachel and Sarah both become Talia, so her star must appear once, where the first was.
SAVED: list[tuple[Voices, Voices]] = [
    ((JESSICA, [RACHEL, LIBRARY, SARAH, JESSICA]), (JADE, [TALIA, LIBRARY, JADE])),
    ((LIBRARY, [LIBRARY]), (LIBRARY, [LIBRARY])),
    ((None, None), (None, None)),
    ((RACHEL, []), (TALIA, [])),
]


async def test_saved_picks_and_stars_move_to_the_replacements() -> None:
    async with database_at_revision("retiringvoices", BEFORE) as url:
        db = await asyncpg.connect(url)
        for number, ((selected, starred), _) in enumerate(SAVED):
            await db.execute(
                "INSERT INTO users (id, email, selected_voice_id, starred_voice_ids)"
                " VALUES ($1, $1 || '@example.com', $2, $3)",
                f"{number:024x}",
                selected,
                starred,
            )
        await migrate_database(url, REVISION)
        rows = await db.fetch("SELECT selected_voice_id, starred_voice_ids FROM users ORDER BY id")
        await db.close()

    assert [tuple(row) for row in rows] == [after for _, after in SAVED]


def test_every_retired_voice_moves_to_one_the_catalog_offers() -> None:
    scripts = ScriptDirectory.from_config(alembic_config())
    replacements: dict[str, str] = present(scripts.get_revision(REVISION)).module.REPLACEMENTS

    assert set(replacements.values()) == VOICE_IDS
    assert not set(replacements) & VOICE_IDS
