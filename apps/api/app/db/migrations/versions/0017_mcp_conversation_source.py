"""Admit the mcp conversation source, for the turns an outside AI app sends over MCP.

Revision ID: 0017_mcp_conversation_source
Revises: 0016_connected_app_asks
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op

_SOURCES_BEFORE = (
    "'background', 'desktop', 'discord', 'imessage', 'mobile', 'slack', 'telegram', 'voice', "
    "'web', 'whatsapp', 'workflow_system'"
)
_SOURCES_AFTER = (
    "'background', 'desktop', 'discord', 'imessage', 'mcp', 'mobile', 'slack', 'telegram', "
    "'voice', 'web', 'whatsapp', 'workflow_system'"
)
_CHANNELS_BEFORE = (
    "'background', 'desktop', 'discord', 'imessage', 'mobile', 'slack', 'system', 'telegram', "
    "'todo', 'voice', 'web', 'whatsapp', 'workflow', 'workflow_system'"
)
_CHANNELS_AFTER = (
    "'background', 'desktop', 'discord', 'imessage', 'mcp', 'mobile', 'slack', 'system', "
    "'telegram', 'todo', 'voice', 'web', 'whatsapp', 'workflow', 'workflow_system'"
)

revision: str = "0017_mcp_conversation_source"
down_revision: str | Sequence[str] | None = "0016_connected_app_asks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _set_check(table: str, column: str, values: str) -> None:
    """Replace a column's CHECK with one over values, in the same transaction, so no write sees neither."""
    name = f"{table}_{column}_check"
    op.execute(f"-- squawk-ignore ban-drop-constraint\nALTER TABLE {table} DROP CONSTRAINT {name}")
    op.create_check_constraint(op.f(name), table, f"{column} IN ({values})")


def upgrade() -> None:
    _set_check("conversations", "source", _SOURCES_AFTER)
    _set_check("browser_tasks", "source", _SOURCES_AFTER)
    _set_check("llm_calls", "channel", _CHANNELS_AFTER)


def downgrade() -> None:
    _set_check("conversations", "source", _SOURCES_BEFORE)
    _set_check("browser_tasks", "source", _SOURCES_BEFORE)
    _set_check("llm_calls", "channel", _CHANNELS_BEFORE)
