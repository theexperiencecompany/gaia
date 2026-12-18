"""A workflow's delivery names the chat app its results go to; move that out of the prompts that said it.

A prompt that named a chat app for its result ("Tell me the entire details in the notification of
whatsapp") overrode the workflow's delivery setting, so a brief workflow sent to WhatsApp alone.
The setting now owns it: delivery_channel holds the app, only a 'now' workflow sends anywhere, and
the rows whose prompt names exactly one personal chat app as where results go are moved onto it.

Revision ID: 0012_workflow_delivery_channel
Revises: 0011_drop_orphan_todo_workflows
Create Date: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0012_workflow_delivery_channel"
down_revision: str | Sequence[str] | None = "0011_drop_orphan_todo_workflows"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_APPS = "(whatsapp|telegram|imessage)"
# "send to my whatsapp", "via WhatsApp notification", "per WhatsApp", "WhatsApp-Erinnerung".
_NAMED_FOR_RESULTS = (
    r"(prompt ~* '\m(notif\w*|send\w*|deliver\w*|liefer\w*|message|nachricht\w*|ping|alert|per|via"
    rf"|über|on|to|of)\s+(\w+\s+){{0,2}}{_APPS}\M'"
    rf" OR prompt ~* '\m{_APPS}[- ](notification|message|nachricht|erinnerung|briefing)')"
    rf" AND prompt !~* 'connect\w*\s+(\w+\s+){{0,2}}{_APPS}'"
    rf" AND (SELECT count(DISTINCT lower(m[1])) FROM regexp_matches(prompt, '{_APPS}', 'gi') m) = 1"
)


def upgrade() -> None:
    op.add_column("workflows", sa.Column("delivery_channel", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("workflows_delivery_channel_check"),
        "workflows",
        "delivery_channel IN ('discord', 'email', 'imessage', 'inapp', 'slack', 'telegram',"
        " 'whatsapp')",
    )
    op.create_check_constraint(
        op.f("workflows_delivery_channel_only_now_check"),
        "workflows",
        "delivery_channel IS NULL OR delivery = 'now'",
    )
    op.execute(
        "UPDATE workflows SET delivery = 'now',"
        f" delivery_channel = lower(substring(prompt from '(?i){_APPS}'))"
        " WHERE source_todo_id IS NULL AND created_via IS DISTINCT FROM 'system'"
        f" AND NOT is_explore AND {_NAMED_FOR_RESULTS}"
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("workflows_delivery_channel_only_now_check"), "workflows", type_="check"
    )
    op.drop_constraint(op.f("workflows_delivery_channel_check"), "workflows", type_="check")
    op.drop_column("workflows", "delivery_channel")
