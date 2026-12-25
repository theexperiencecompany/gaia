"""Move saved voices off the ElevenLabs ones that are retired, onto their replacements.

Revision ID: 0035_retiring_voices
Revises: 0034_repair_profile_phrases
Create Date: 2026-12-25
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "0035_retiring_voices"
down_revision: str | Sequence[str] | None = "0034_repair_profile_phrases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REPLACEMENTS: dict[str, str] = {
    # ElevenLabs' suggested replacements for the Default voices expiring 2026-12-31.
    "CwhRBWXzGAHq8TQ4Fs17": "gOupLcAkjEnguROwi4oS",  # Roger -> Darian
    "EXAVITQu4vr4xnSDxMaL": "OZ0L6eISlOejga3XjDFt",  # Sarah -> Talia
    "FGY2WhTYpPnrIDTdsKH5": "WQP7cQUF5aAS6Axh5yaa",  # Laura -> Elara
    "IKne3meq5aSn9XLyUdCD": "jSuBIjxMKhqIfb0wCK1F",  # Charlie -> Baxter
    "JBFqnCBsd6RMkjVDRZzb": "6WwXjDDEMyNmFG95zycZ",  # George -> Eldrin
    "N2lVS1w4EtoT3dr4eOWO": "fs2OqxduwXgp9foh2xjK",  # Callum -> Callum
    "SAz9YHcvj6GT2YYXdXww": "dvbL7qkNGZY1IqPGZAjM",  # River -> Elowen
    "SOYHLrjzK2X1ezoPC6cr": "10NkTYmU7tSz3Kkl3Lex",  # Harry -> Kaelen
    "TX3LPaxmHKxFdv7VOQHJ": "ktkP7Nsj67dw2zcplQYt",  # Liam -> Lawrence
    "Xb7hH8MSUJpSbSDYk0k2": "BFd5oBc2DDna33pSi4Gf",  # Alice -> Alicia
    "XrExE9yKIg1WjnnlVkGX": "QtY3JBOUKEB5xzrRfOKc",  # Matilda -> Maisie
    "bIHbv24MWmeRgasZH58o": "7QN34D2r3hCNwbOYIeK0",  # Will -> Warren
    "cgSgspJ2msm6clMCkdW9": "g7LVvkPWALzPxOQbF6OE",  # Jessica -> Jade
    "cjVigY5qzO86Huf0OWal": "l7kNoIfnJKPg7779LI2t",  # Eric -> Eddie
    "iP95p4xoKVk53GoZ742B": "AaOhDHYJ1XLZk74lXhdE",  # Chris -> Caleb
    "nPczCjzI2devNBz1zQrb": "8dEUmyPMdDdK91vboYih",  # Brian -> Sawyer
    "onwK4e9ZLuTAKqWW03F9": "fnYMz3F5gMEDGMWcH1ex",  # Daniel -> Finley
    "pFZP5JQG7iQjIQuC4Bku": "22N9cF8z0o7y23njdyaY",  # Lily -> Florence
    "pqHfZKP75CvOlQylNhV4": "FrS6cKLB1wg4WYgPa9GW",  # Bill -> Wyatt
    # Voices its table does not cover (four Legacy, plus Adam and Bella): our closest match.
    "21m00Tcm4TlvDq8ikWAM": "OZ0L6eISlOejga3XjDFt",  # Rachel -> Talia
    "XB0fDUnXU5powFXDhCwa": "22N9cF8z0o7y23njdyaY",  # Charlotte -> Florence
    "pNInz6obpgDQGcFmaJgB": "8dEUmyPMdDdK91vboYih",  # Adam -> Sawyer
    "TxGEqnHWrfWFTfGW9XjX": "gOupLcAkjEnguROwi4oS",  # Josh -> Darian
    "ErXwobaYiN019PkySvjV": "ktkP7Nsj67dw2zcplQYt",  # Antoni -> Lawrence
    "hpp4J3VqNfWAUOO0d1Us": "OZ0L6eISlOejga3XjDFt",  # Bella -> Talia
}

_USERS = sa.table(
    "users",
    sa.column("selected_voice_id", sa.Text),
    sa.column("starred_voice_ids", ARRAY(sa.Text)),
)


def upgrade() -> None:
    selected, starred = _USERS.c.selected_voice_id, _USERS.c.starred_voice_ids
    for old, new in REPLACEMENTS.items():
        op.execute(_USERS.update().where(selected == old).values(selected_voice_id=new))
        op.execute(
            _USERS.update()
            .where(starred.any(old))
            .values(starred_voice_ids=sa.func.array_replace(starred, old, new))
        )
    # Two retired voices can share a replacement, so each star is kept once, in its first place.
    op.execute(
        "UPDATE users SET starred_voice_ids = ARRAY("
        " SELECT star.id FROM unnest(users.starred_voice_ids) WITH ORDINALITY AS star(id, place)"
        " GROUP BY star.id ORDER BY min(star.place))"
        " WHERE cardinality(starred_voice_ids)"
        " > (SELECT count(DISTINCT star.id) FROM unnest(users.starred_voice_ids) AS star(id))"
    )


def downgrade() -> None:
    """Nothing to restore: a moved pick cannot be told from one the user made."""
