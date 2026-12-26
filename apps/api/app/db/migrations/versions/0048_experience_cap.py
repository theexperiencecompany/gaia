"""Let a GAIA wear the Experience cap.

Revision ID: 0048_experience_cap
Revises: 0047_llm_call_profile
Create Date: 2026-12-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0048_experience_cap"
down_revision: str | Sequence[str] | None = "0047_llm_call_profile"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "user_mascots_headwear_check"


def upgrade() -> None:
    # Recreated below with one more hat, so nothing it refused before gets in.
    op.execute(
        "-- squawk-ignore ban-drop-constraint\n"
        "ALTER TABLE user_mascots DROP CONSTRAINT user_mascots_headwear_check"
    )
    op.create_check_constraint(
        op.f(_CHECK),
        "user_mascots",
        "headwear IN ("
        "'antlers', 'bear-hood', 'beret', 'bow', 'bucket-hat', 'cat-hood', 'crown', "
        "'dad-cap', 'experience-cap', 'fisherman-beanie', 'flower', 'flower-crown', "
        "'grad-cap', 'hoodie', 'laurel', 'party-hat', 'santa', 'straw-hat', 'western-hat', "
        "'wizard')",
    )


def downgrade() -> None:
    op.execute("UPDATE user_mascots SET headwear = 'dad-cap' WHERE headwear = 'experience-cap'")
    op.drop_constraint(op.f(_CHECK), "user_mascots", type_="check")
    op.create_check_constraint(
        op.f(_CHECK),
        "user_mascots",
        "headwear IN ("
        "'antlers', 'bear-hood', 'beret', 'bow', 'bucket-hat', 'cat-hood', 'crown', "
        "'dad-cap', 'fisherman-beanie', 'flower', 'flower-crown', 'grad-cap', 'hoodie', "
        "'laurel', 'party-hat', 'santa', 'straw-hat', 'western-hat', 'wizard')",
    )
