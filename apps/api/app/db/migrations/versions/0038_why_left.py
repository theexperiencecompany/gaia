"""Add user_why_left for the recovery email's answers, and let the outbox owe a marketing removal.

Revision ID: 0038_why_left
Revises: 0037_daily_product_totals
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0038_why_left"
down_revision: str | Sequence[str] | None = "0037_daily_product_totals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "outbox_effect_check"
_BEFORE = (
    "'account_deletion', 'account_deletion_email', 'apple_ended_email', 'email',"
    " 'inbox_desk_provision', 'paid_person_sync', 'provider_account_revoke', 'seller_overlap',"
    " 'subscription_welcome_email', 'subscription_workflow_sync', 'support_emails'"
)
_AFTER = (
    "'account_deletion', 'account_deletion_email', 'apple_ended_email', 'email',"
    " 'inbox_desk_provision', 'marketing_contact_removal', 'paid_person_sync',"
    " 'provider_account_revoke', 'seller_overlap', 'subscription_welcome_email',"
    " 'subscription_workflow_sync', 'support_emails'"
)


def _allow(effects: str) -> None:
    op.execute(
        f"-- squawk-ignore ban-drop-constraint\nALTER TABLE outbox DROP CONSTRAINT {_CHECK}"
    )
    op.create_check_constraint(op.f(_CHECK), "outbox", f"effect IN ({effects})")


def upgrade() -> None:
    _allow(_AFTER)
    op.create_table(
        "user_why_left",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("token", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "reason IN ('not_now', 'payment_failed', 'too_expensive', 'unsure_what_it_does')",
            name=op.f("user_why_left_reason_check"),
        ),
        sa.CheckConstraint("token <> ''", name=op.f("user_why_left_token_nonblank_check")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("user_why_left_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("user_why_left_pkey")),
        sa.UniqueConstraint("token", name=op.f("user_why_left_token_key")),
        comment='A user\'s answer link for "What stopped you?", and the answer once given.',
    )


def downgrade() -> None:
    op.execute("DELETE FROM outbox WHERE effect = 'marketing_contact_removal'")
    _allow(_BEFORE)
    op.drop_table("user_why_left")
