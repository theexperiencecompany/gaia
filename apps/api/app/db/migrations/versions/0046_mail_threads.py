"""Keep where each followed mail thread stands, and let every open task reach its last day.

A thread's place starts empty: the first morning read fills it, and closes the threads that went
quiet long ago.

Revision ID: 0046_mail_threads
Revises: 0045_links_of_tasks
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

from app.db.tables.touch import touch_trigger

revision: str = "0046_mail_threads"
down_revision: str | Sequence[str] | None = "0045_links_of_tasks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ISSUED_BY_GMAIL = "An id the integration the row names issues; not a row of ours"
_RECORDED = "Recorded for analysis by operator queries; the app writes it, SQL reads it"
_EFFECTS = (
    "account_deletion",
    "account_deletion_email",
    "apple_ended_email",
    "email",
    "inbox_desk_provision",
    "marketing_contact_removal",
    "paid_person_sync",
    "provider_account_revoke",
    "seller_overlap",
    "subscription_welcome_email",
    "subscription_workflow_sync",
    "support_emails",
    "task_asks",
    "task_held_results",
    "task_listener",
    "task_offer",
    "task_reminder",
    "task_run",
    "tell",
)
_RUN_MODES = ("agent", "heal", "replay", "replay_fallback", "system")
_PAST_LAST_DAY = "expires_at IS NOT NULL AND completed_at IS NULL"
_NO_REPLY_DUE = f"{_PAST_LAST_DAY} AND NOT (flags && ARRAY['needs_reply', 'waiting_for_reply'])"


def upgrade() -> None:
    op.create_table(
        "task_mail_threads",
        sa.Column("task_id", sa.Text(), nullable=False),
        sa.Column("last_message_id", sa.Text(), nullable=False, comment=_ISSUED_BY_GMAIL),
        sa.Column("draft_id", sa.Text(), nullable=True, comment=_ISSUED_BY_GMAIL),
        sa.Column("draft_message_id", sa.Text(), nullable=True, comment=_ISSUED_BY_GMAIL),
        sa.Column("draft_for", sa.Text(), nullable=True, comment=_ISSUED_BY_GMAIL),
        sa.Column("draft_thread_id", sa.Text(), nullable=True, comment=_ISSUED_BY_GMAIL),
        sa.Column("nudged_for", sa.Text(), nullable=True, comment=_ISSUED_BY_GMAIL),
        sa.Column("asked_for", sa.Text(), nullable=True, comment=_ISSUED_BY_GMAIL),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "num_nulls(draft_id, draft_message_id, draft_for) IN (0, 3)",
            name=op.f("task_mail_threads_draft_whole_check"),
        ),
        sa.CheckConstraint(
            "draft_thread_id IS NULL OR draft_id IS NOT NULL",
            name=op.f("task_mail_threads_draft_thread_of_a_draft_check"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["tasks.id"],
            name=op.f("task_mail_threads_task_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("task_id", name=op.f("task_mail_threads_pkey")),
        comment="Where a mail thread's task stands with its thread: the last message dealt with, and "
        "what was done for it.\n\nEach *_for column names the message something was done for, so it "
        "is done once a message.",
    )
    op.execute(touch_trigger("task_mail_threads"))
    _last_day_index(_PAST_LAST_DAY)
    _admit("task_runs", "run_mode", (*_RUN_MODES, "job"))
    _admit("outbox", "effect", (*_EFFECTS, "task_message"))
    op.alter_column("task_runs", "run_mode", comment=None, existing_comment=_RECORDED)


def downgrade() -> None:
    op.alter_column("task_runs", "run_mode", comment=_RECORDED, existing_comment=None)
    op.execute("DELETE FROM outbox WHERE effect = 'task_message'")
    _admit("outbox", "effect", _EFFECTS)
    op.execute("UPDATE task_runs SET run_mode = 'system' WHERE run_mode = 'job'")
    _admit("task_runs", "run_mode", _RUN_MODES)
    _last_day_index(_NO_REPLY_DUE)
    op.drop_table("task_mail_threads")


def _last_day_index(where: str) -> None:
    # One small table, in the release's own transaction: nothing waits on the lock for long.
    op.execute("-- squawk-ignore require-concurrent-index-deletion\nDROP INDEX ix_tasks_expires_at")
    op.create_index("ix_tasks_expires_at", "tasks", ["expires_at"], postgresql_where=sa.text(where))


def _admit(table: str, column: str, values: Sequence[str]) -> None:
    """Replace a column's list of values, in one transaction, so no write meets neither."""
    name = f"{table}_{column}_check"
    listed = ", ".join(f"'{value}'" for value in sorted(values))
    op.execute(f"-- squawk-ignore ban-drop-constraint\nALTER TABLE {table} DROP CONSTRAINT {name}")
    op.create_check_constraint(op.f(name), table, f"{column} IN ({listed})")
