"""Add account_deletions, and let the outbox run a deletion's work.

An account its owner deletes waits there for 14 days, then is erased.

Revision ID: 0036_account_deletions
Revises: 0035_deleted_account_summaries
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.db.tables.touch import drop_touch_trigger, touch_trigger

revision: str = "0036_account_deletions"
down_revision: str | Sequence[str] | None = "0035_deleted_account_summaries"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EFFECTS = (
    "'apple_ended_email', 'email', 'inbox_desk_provision', 'paid_person_sync',"
    " 'provider_account_revoke', 'seller_overlap', 'subscription_welcome_email',"
    " 'subscription_workflow_sync', 'support_emails'"
)


def _replace_effect_check(effects: str) -> None:
    # Replaced at once by one naming the new set: no row ever sits unguarded.
    op.execute(
        "-- squawk-ignore ban-drop-constraint\n"
        "ALTER TABLE outbox DROP CONSTRAINT outbox_effect_check"
    )
    op.create_check_constraint(op.f("outbox_effect_check"), "outbox", f"effect IN ({effects})")


def upgrade() -> None:
    op.create_table('account_deletions',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('requested_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('erase_after', sa.DateTime(timezone=True), nullable=False),
    sa.Column('surface', sa.Text(), nullable=False),
    sa.Column('plan', sa.Text(), nullable=False, comment='The plan when the account asked, which asking then ends'),
    sa.Column('had_subscription', sa.Boolean(), nullable=False, comment='Whether the account had a subscription GAIA can cancel when it asked'),
    sa.Column('connected_apps', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False, comment='The apps connected when the account asked, which asking then disconnects'),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False, comment='Erase runs started; above 0 the account can no longer be restored'),
    sa.Column('run_after', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False, comment="When a run may next claim the account: a claim's lease, or the wait after a failure"),
    sa.Column('last_error', sa.Text(), nullable=True, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("plan IN ('free', 'pro')", name=op.f('account_deletions_plan_check')),
    sa.CheckConstraint("surface IN ('phone', 'web')", name=op.f('account_deletions_surface_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('account_deletions_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', name=op.f('account_deletions_pkey')),
    comment='An account its owner asked to delete: locked now, erased once erase_after passes. Restoring deletes the row.'
    )
    op.create_index('ix_account_deletions_erase_after', 'account_deletions', ['erase_after'], unique=False)
    op.execute(touch_trigger("account_deletions"))
    _replace_effect_check(f"'account_deletion', 'account_deletion_email', {_EFFECTS}")


def downgrade() -> None:
    op.execute("DELETE FROM outbox WHERE effect IN ('account_deletion', 'account_deletion_email')")
    _replace_effect_check(_EFFECTS)
    op.execute(drop_touch_trigger("account_deletions"))
    op.drop_table("account_deletions")
