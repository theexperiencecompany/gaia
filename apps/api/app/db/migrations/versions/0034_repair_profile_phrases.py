"""Repair holo card phrases saved as the Python repr of model output, leaving the text it held.

Revision ID: 0034_repair_profile_phrases
Revises: 0033_outbox_email_effect
Create Date: 2026-12-25
"""

from collections.abc import Sequence

revision: str = "0034_repair_profile_phrases"
down_revision: str | Sequence[str] | None = "0033_outbox_email_effect"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Not written yet: the test must be seen failing first."""


def downgrade() -> None:
    """Nothing to restore: the damaged values were never meant to be stored."""
