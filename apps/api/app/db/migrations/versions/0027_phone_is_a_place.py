"""Admit the phone as a place news is sent to, and the standing chat that keeps it.

Revision ID: 0027_phone_is_a_place
Revises: 0026_seller_overlap_effect
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

_CHAT_APPS = ("discord", "imessage", "slack", "telegram", "whatsapp")
_CHANNELS = ("discord", "email", "imessage", "inapp", "slack", "telegram", "whatsapp")
_DELIVERED_ON = (*_CHANNELS, "conversation", "push")
_PURPOSES = (
    "briefing",
    "connected_apps",
    "email_processing",
    "getting_started",
    "holo_card",
    "other",
    "reminder_processing",
    "workflow_execution",
)

revision: str = "0027_phone_is_a_place"
down_revision: str | Sequence[str] | None = "0026_seller_overlap_effect"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _set_check(table: str, column: str, values: Sequence[str], *, is_array: bool = False) -> None:
    """Replace a column's CHECK with one over values, in the same transaction, so no write sees neither."""
    name = f"{table}_{column}_check"
    listed = ", ".join(f"'{value}'" for value in sorted(values))
    rule = f"{column} <@ ARRAY[{listed}]::text[]" if is_array else f"{column} IN ({listed})"
    op.execute(f"-- squawk-ignore ban-drop-constraint\nALTER TABLE {table} DROP CONSTRAINT {name}")
    op.create_check_constraint(op.f(name), table, rule)


def _set_checks(phone: Sequence[str], purposes: Sequence[str]) -> None:
    _set_check("users", "chat_channel_priority", (*_CHAT_APPS, *phone), is_array=True)
    _set_check("briefings", "delivered_channels", (*_DELIVERED_ON, *phone), is_array=True)
    _set_check("notification_channels", "channel_type", (*_DELIVERED_ON, *phone))
    _set_check("workflows", "delivery_channel", (*_CHANNELS, *phone))
    _set_check("conversations", "system_purpose", (*_PURPOSES, *purposes))


def upgrade() -> None:
    _set_checks(("mobile",), ("from_gaia",))


def downgrade() -> None:
    _set_checks((), ())
