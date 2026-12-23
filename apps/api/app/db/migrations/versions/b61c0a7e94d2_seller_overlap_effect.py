"""Let the outbox owe the check that someone is not paying two sellers.

Revision ID: b61c0a7e94d2
Revises: dfd3254192b4
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "b61c0a7e94d2"
down_revision: str | Sequence[str] | None = "dfd3254192b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "outbox_effect_check"
_BEFORE = (
    "'inbox_desk_provision', 'paid_person_sync', 'provider_account_revoke',"
    " {}'subscription_welcome_email', 'subscription_workflow_sync', 'support_emails'"
)


def _allow(effects: str) -> None:
    op.drop_constraint(op.f(_CHECK), "outbox", type_="check")
    op.create_check_constraint(op.f(_CHECK), "outbox", f"effect IN ({effects})")


def upgrade() -> None:
    _allow(_BEFORE.format("'seller_overlap', "))


def downgrade() -> None:
    op.execute("DELETE FROM outbox WHERE effect = 'seller_overlap'")
    _allow(_BEFORE.format(""))
