"""Let the outbox owe an email, so every email GAIA sends is retried and sent once.

Revision ID: 0033_outbox_email_effect
Revises: 0032_push_token_phone_index
Create Date: 2026-12-25
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0033_outbox_email_effect"
down_revision: str | Sequence[str] | None = "0032_push_token_phone_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "outbox_effect_check"
_BEFORE = (
    "'apple_ended_email', 'inbox_desk_provision', 'paid_person_sync', 'provider_account_revoke',"
    " 'seller_overlap', 'subscription_welcome_email', 'subscription_workflow_sync',"
    " 'support_emails'"
)
_AFTER = (
    "'apple_ended_email', 'email', 'inbox_desk_provision', 'paid_person_sync',"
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


def downgrade() -> None:
    op.execute("DELETE FROM outbox WHERE effect = 'email'")
    _allow(_BEFORE)
