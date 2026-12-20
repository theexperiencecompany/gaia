"""Let an outside app's grant own a ledger ask in its own chat, and index a call's ended asks in a chat.

Revision ID: 0016_connected_app_asks
Revises: 0015_connected_app_devices
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op

_PURPOSES_BEFORE = (
    "'briefing', 'email_processing', 'getting_started', 'holo_card', 'other', "
    "'reminder_processing', 'workflow_execution'"
)
_PURPOSES_AFTER = (
    "'briefing', 'connected_apps', 'email_processing', 'getting_started', 'holo_card', "
    "'other', 'reminder_processing', 'workflow_execution'"
)

revision: str = "0016_connected_app_asks"
down_revision: str | Sequence[str] | None = "0015_connected_app_devices"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _set_check(table: str, column: str, values: str) -> None:
    """Replace a column's CHECK with one over values, in the same transaction, so no write sees neither."""
    name = f"{table}_{column}_check"
    op.execute(f"-- squawk-ignore ban-drop-constraint\nALTER TABLE {table} DROP CONSTRAINT {name}")
    op.create_check_constraint(op.f(name), table, f"{column} IN ({values})")


def upgrade() -> None:
    _set_check("conversations", "system_purpose", _PURPOSES_AFTER)
    _set_check("approval_ledger", "owner_run_type", "'connected_app', 'todo', 'workflow'")
    op.create_index(
        "ix_approval_ledger_conversation_id_fingerprint_created_at",
        "approval_ledger",
        ["conversation_id", "fingerprint", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    _set_check("conversations", "system_purpose", _PURPOSES_BEFORE)
    op.drop_index(
        "ix_approval_ledger_conversation_id_fingerprint_created_at", table_name="approval_ledger"
    )
    _set_check("approval_ledger", "owner_run_type", "'todo', 'workflow'")
