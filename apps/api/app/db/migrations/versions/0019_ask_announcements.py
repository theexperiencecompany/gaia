"""Track which asks the user was told, tie a held ask to its question, and address an approval to a chat.

A wait carries where its question stands in reaching the user (queued, held by an ask
batch under a lease, or told). A held ask in the brief names its wait and goes with it once
the user answers. A background work's approval records the bot chat it was sent to,
so a reply there decides it.

Revision ID: 0019_ask_announcements
Revises: 0018_conversation_connected_app
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0019_ask_announcements"
down_revision: str | Sequence[str] | None = "0018_conversation_connected_app"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ANNOUNCEMENT_INDEX_WHERE = "announcement IN ('pending', 'claimed')"


def upgrade() -> None:
    op.add_column("waits", sa.Column("connects_integration", sa.Text(), nullable=True))
    op.add_column("waits", sa.Column("announcement", sa.Text(), nullable=True))
    op.add_column("waits", sa.Column("announcement_claimed_by", sa.Text(), nullable=True))
    op.add_column(
        "waits", sa.Column("announcement_claimed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_check_constraint(
        op.f("waits_announcement_check"), "waits", "announcement IN ('claimed', 'pending', 'sent', 'skipped')"
    )
    op.create_check_constraint(
        op.f("waits_announcement_claim_whole_check"),
        "waits",
        "(announcement_claimed_by IS NULL) = (announcement_claimed_at IS NULL)",
    )
    op.create_unique_constraint(op.f("waits_id_user_id_key"), "waits", ["id", "user_id"])
    op.create_index(
        "ix_waits_user_id_announcement",
        "waits",
        ["user_id", "announcement"],
        postgresql_where=sa.text(ANNOUNCEMENT_INDEX_WHERE),
    )

    op.add_column("approval_ledger", sa.Column("reply_to", sa.Text(), nullable=True))
    op.create_index(
        "ix_approval_ledger_user_id_reply_to",
        "approval_ledger",
        ["user_id", "reply_to"],
        postgresql_where=sa.text("reply_to IS NOT NULL AND outcome IS NULL"),
    )

    op.add_column("pending_brief_items", sa.Column("ask_wait_id", sa.Text(), nullable=True))
    # The check is replaced at once by one admitting the new source: no row ever sits unguarded.
    op.execute(
        "-- squawk-ignore ban-drop-constraint\n"
        "ALTER TABLE pending_brief_items DROP CONSTRAINT pending_brief_items_source_check"
    )
    op.create_check_constraint(
        op.f("pending_brief_items_source_check"),
        "pending_brief_items",
        "source IN ('ask', 'todo', 'workflow')",
    )
    # A held ask names the todo or workflow that asked, so moving its delivery to now releases it.
    for owner, column, source in (
        ("workflow", "workflow_id", "workflow"),
        ("todo", "todo_id", "todo"),
    ):
        name = f"pending_brief_items_{column}_only_from_a_{owner}_check"
        op.execute(
            f"-- squawk-ignore ban-drop-constraint\nALTER TABLE pending_brief_items DROP CONSTRAINT {name}"
        )
        op.create_check_constraint(
            op.f(name),
            "pending_brief_items",
            f"source IN ('ask', '{source}') OR {column} IS NULL",
        )
    op.create_check_constraint(
        op.f("pending_brief_items_ask_wait_id_only_from_an_ask_check"),
        "pending_brief_items",
        "(source = 'ask') = (ask_wait_id IS NOT NULL)",
    )
    op.create_foreign_key(
        op.f("pending_brief_items_ask_wait_id_user_id_fkey"),
        "pending_brief_items",
        "waits",
        ["ask_wait_id", "user_id"],
        ["id", "user_id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_pending_brief_items_ask_wait_id_user_id",
        "pending_brief_items",
        ["ask_wait_id", "user_id"],
        postgresql_where=sa.text("ask_wait_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_approval_ledger_user_id_reply_to",
        table_name="approval_ledger",
        postgresql_where=sa.text("reply_to IS NOT NULL AND outcome IS NULL"),
    )
    op.drop_column("approval_ledger", "reply_to")
    op.drop_index(
        "ix_pending_brief_items_ask_wait_id_user_id",
        table_name="pending_brief_items",
        postgresql_where=sa.text("ask_wait_id IS NOT NULL"),
    )
    op.drop_constraint(op.f("pending_brief_items_ask_wait_id_user_id_fkey"), "pending_brief_items", type_="foreignkey"
    )
    op.drop_constraint(op.f("pending_brief_items_ask_wait_id_only_from_an_ask_check"),
        "pending_brief_items",
        type_="check",
    )
    op.execute("DELETE FROM pending_brief_items WHERE source = 'ask'")
    for owner, column in (("workflow", "workflow_id"), ("todo", "todo_id")):
        name = f"pending_brief_items_{column}_only_from_a_{owner}_check"
        op.drop_constraint(op.f(name), "pending_brief_items", type_="check")
        op.create_check_constraint(
            op.f(name), "pending_brief_items", f"source = '{owner}' OR {column} IS NULL"
        )
    op.drop_constraint(op.f("pending_brief_items_source_check"), "pending_brief_items", type_="check")
    op.create_check_constraint(
        op.f("pending_brief_items_source_check"),
        "pending_brief_items",
        "source IN ('todo', 'workflow')",
    )
    op.drop_column("pending_brief_items", "ask_wait_id")
    op.drop_index(
        "ix_waits_user_id_announcement",
        table_name="waits",
        postgresql_where=sa.text(ANNOUNCEMENT_INDEX_WHERE),
    )
    op.drop_constraint(op.f("waits_id_user_id_key"), "waits", type_="unique")
    op.drop_constraint(op.f("waits_announcement_claim_whole_check"), "waits", type_="check")
    op.drop_constraint(op.f("waits_announcement_check"), "waits", type_="check")
    op.drop_column("waits", "announcement_claimed_at")
    op.drop_column("waits", "announcement_claimed_by")
    op.drop_column("waits", "announcement")
    op.drop_column("waits", "connects_integration")
