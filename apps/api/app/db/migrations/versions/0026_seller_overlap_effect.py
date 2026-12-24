"""Let the outbox owe what a second seller brings: the overlap check and the word that Apple's ended.

Revision ID: 0026_seller_overlap_effect
Revises: 0025_apple_as_a_seller
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0026_seller_overlap_effect"
down_revision: str | Sequence[str] | None = "0025_apple_as_a_seller"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "outbox_effect_check"
_BEFORE = (
    "'inbox_desk_provision', 'paid_person_sync', 'provider_account_revoke',"
    " 'subscription_welcome_email', 'subscription_workflow_sync', 'support_emails'"
)
_AFTER = (
    "'apple_ended_email', 'inbox_desk_provision', 'paid_person_sync', 'provider_account_revoke',"
    " 'seller_overlap', 'subscription_welcome_email', 'subscription_workflow_sync',"
    " 'support_emails'"
)


def _allow(effects: str) -> None:
    op.execute(
        f"-- squawk-ignore ban-drop-constraint\nALTER TABLE outbox DROP CONSTRAINT {_CHECK}"
    )
    op.create_check_constraint(op.f(_CHECK), "outbox", f"effect IN ({effects})")


def upgrade() -> None:
    _allow(_AFTER)


def downgrade() -> None:
    op.execute("DELETE FROM outbox WHERE effect IN ('apple_ended_email', 'seller_overlap')")
    _allow(_BEFORE)
