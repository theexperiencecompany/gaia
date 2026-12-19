"""Let an outside app's grant own a ledger ask in its own chat, and index a call's ended asks in a chat.

Revision ID: 0011_connected_app_asks
Revises: 0010_connected_app_devices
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

revision: str = "0011_connected_app_asks"
down_revision: str | Sequence[str] | None = "0010_connected_app_devices"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _set_system_purposes(purposes: str) -> None:
    op.drop_constraint(op.f("conversations_system_purpose_check"), "conversations", type_="check")
    op.create_check_constraint(
        op.f("conversations_system_purpose_check"),
        "conversations",
        f"system_purpose IN ({purposes})",
    )


def upgrade() -> None:
    _set_system_purposes(_PURPOSES_AFTER)
    op.drop_constraint(
        op.f("approval_ledger_owner_run_type_check"), "approval_ledger", type_="check"
    )
    op.create_check_constraint(
        op.f("approval_ledger_owner_run_type_check"),
        "approval_ledger",
        "owner_run_type IN ('connected_app', 'todo', 'workflow')",
    )
    op.create_index(
        "ix_approval_ledger_conversation_id_fingerprint_created_at",
        "approval_ledger",
        ["conversation_id", "fingerprint", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    _set_system_purposes(_PURPOSES_BEFORE)
    op.drop_index(
        "ix_approval_ledger_conversation_id_fingerprint_created_at", table_name="approval_ledger"
    )
    op.drop_constraint(
        op.f("approval_ledger_owner_run_type_check"), "approval_ledger", type_="check"
    )
    op.create_check_constraint(
        op.f("approval_ledger_owner_run_type_check"),
        "approval_ledger",
        "owner_run_type IN ('todo', 'workflow')",
    )
