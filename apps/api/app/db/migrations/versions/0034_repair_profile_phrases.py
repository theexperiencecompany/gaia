"""Repair holo card phrases saved as the Python repr of model output, leaving the text it held.

Revision ID: 0034_repair_profile_phrases
Revises: 0033_outbox_email_effect
Create Date: 2026-12-25
"""

import ast
from collections.abc import Sequence

from alembic import context, op
import sqlalchemy as sa

revision: str = "0034_repair_profile_phrases"
down_revision: str | Sequence[str] | None = "0033_outbox_email_effect"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BLOCK_KEYS = {"extras", "index", "text", "type"}


def _text_of(user_id: str, stored: str) -> str | None:
    """Return the text of a repr of exactly one text block, or None for any other literal."""
    try:
        value: object = ast.literal_eval(stored)
    except (SyntaxError, ValueError):
        # Unchained: the parser's message would put the user's phrase in the release log.
        raise ValueError(f"personality_phrase of user {user_id} does not parse") from None
    match value:
        case [{"type": "text", "text": str(text)} as block] if block.keys() == _BLOCK_KEYS:
            return text.strip().strip('"').strip("'")
        case _:
            return None


def upgrade() -> None:
    # Offline SQL (db:lint) reads no rows, and Python is what parses the repr.
    if context.is_offline_mode():
        return
    bind = op.get_bind()
    damaged = bind.execute(
        sa.text(
            "SELECT user_id, personality_phrase FROM user_onboarding"
            " WHERE personality_phrase LIKE '[{%' FOR UPDATE"
        )
    ).all()
    repairs = [
        {"user_id": user_id, "phrase": phrase}
        for user_id, stored in damaged
        if (phrase := _text_of(user_id, stored)) is not None
    ]
    if repairs:
        bind.execute(
            sa.text(
                "UPDATE user_onboarding SET personality_phrase = :phrase WHERE user_id = :user_id"
            ),
            repairs,
        )


def downgrade() -> None:
    """Nothing to restore: the damaged values were never meant to be stored."""
