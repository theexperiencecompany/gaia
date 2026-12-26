"""Drop what was left of the marketing list kept in Resend: a users column and an outbox effect.

Revision ID: 0045_marketing_list_gone
Revises: 0044_retiring_voices
Create Date: 2026-12-26
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0045_marketing_list_gone"
down_revision: str | Sequence[str] | None = "0044_retiring_voices"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "outbox_effect_check"
_BEFORE = (
    "'account_deletion', 'account_deletion_email', 'apple_ended_email', 'email',"
    " 'inbox_desk_provision', 'marketing_contact_removal', 'paid_person_sync',"
    " 'provider_account_revoke', 'seller_overlap', 'subscription_welcome_email',"
    " 'subscription_workflow_sync', 'support_emails'"
)
_AFTER = (
    "'account_deletion', 'account_deletion_email', 'apple_ended_email', 'email',"
    " 'inbox_desk_provision', 'paid_person_sync', 'provider_account_revoke', 'seller_overlap',"
    " 'subscription_welcome_email', 'subscription_workflow_sync', 'support_emails'"
)


def _allow(effects: str) -> None:
    op.execute(
        f"-- squawk-ignore ban-drop-constraint\nALTER TABLE outbox DROP CONSTRAINT {_CHECK}"
    )
    op.create_check_constraint(op.f(_CHECK), "outbox", f"effect IN ({effects})")


def upgrade() -> None:
    # Work for a list that no longer exists, so there is nothing to finish.
    op.execute(
        "DELETE FROM outbox WHERE effect = 'marketing_contact_removal'"
        " OR (effect = 'account_deletion' AND payload ->> 'task' = 'leave_marketing')"
    )
    _allow(_AFTER)
    op.execute(
        "-- squawk-ignore ban-drop-column\nALTER TABLE users DROP COLUMN marketing_contact_added_at"
    )


def downgrade() -> None:
    op.add_column(
        "users", sa.Column("marketing_contact_added_at", sa.DateTime(timezone=True), nullable=True)
    )
    _allow(_BEFORE)
