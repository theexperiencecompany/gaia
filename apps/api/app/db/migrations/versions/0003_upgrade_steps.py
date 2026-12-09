"""Record the self-host data upgrade steps applied to this database, beside the data they changed.

Revision ID: 0003_upgrade_steps
Revises: 0002_schema
Create Date: 2026-12-09
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0003_upgrade_steps"
down_revision: str | Sequence[str] | None = "0002_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "upgrade_steps",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column(
            "applied_at",
            sa.DateTime(timezone=True),
            nullable=False,
            comment="When the step's verify passed; read and written by the self-host CLI (packages/cli/src/upgrades/record.ts)",
        ),
        sa.Column(
            "release",
            sa.Text(),
            nullable=False,
            comment="The GAIA release the install ran when the step applied; older ones can't read it; read and written by the self-host CLI (packages/cli/src/upgrades/record.ts)",
        ),
        sa.CheckConstraint("id <> ''", name=op.f("upgrade_steps_id_nonblank_check")),
        sa.PrimaryKeyConstraint("id", name=op.f("upgrade_steps_pkey")),
        comment="A self-host data upgrade step (packages/cli/src/upgrades) applied to this database; no row means pending.",
    )


def downgrade() -> None:
    op.drop_table("upgrade_steps")
