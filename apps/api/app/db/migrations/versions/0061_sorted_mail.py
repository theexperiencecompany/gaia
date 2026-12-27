"""Keep the inbox in groups, one answer for many people, and which replies may go by themselves.

Revision ID: 0061_sorted_mail
Revises: 0060_answers_held
Create Date: 2026-12-25
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

from app.db.tables.touch import touch_trigger

revision: str = "0061_sorted_mail"
down_revision: str | Sequence[str] | None = "0060_answers_held"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SOURCES = ("app_learner", "gmail_thread", "inbox_desk")
_REPLY_KINDS = "'answer', 'follow_up', 'other', 'thanks'"
_NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "sorted_mail",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("message_id", sa.Text(), nullable=False),
        sa.Column(
            "thread_id",
            sa.Text(),
            nullable=False,
            comment="An id the integration the row names issues; not a row of ours",
        ),
        sa.Column(
            "account_id",
            sa.Text(),
            nullable=True,
            comment="The mailbox it is in; NULL is the primary one",
        ),
        sa.Column("from_name", sa.Text(), nullable=False),
        sa.Column("from_address", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("snippet", sa.Text(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("mail_group", sa.Text(), nullable=False),
        sa.Column(
            "question",
            sa.Text(),
            nullable=True,
            comment="What a customer asks, in the same words for everyone who asks it",
        ),
        sa.Column(
            "answered_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the one answer to everyone who asked it went to them",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.CheckConstraint(
            "mail_group IN ('alerts', 'calendar', 'customers', 'newsletters', 'other', "
            "'people', 'receipts')",
            name=op.f("sorted_mail_mail_group_check"),
        ),
        sa.CheckConstraint("message_id <> ''", name=op.f("sorted_mail_message_id_nonblank_check")),
        sa.CheckConstraint("question <> ''", name=op.f("sorted_mail_question_nonblank_check")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("sorted_mail_user_id_fkey"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["user_integration_accounts.id"],
            name=op.f("sorted_mail_account_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "message_id", name=op.f("sorted_mail_pkey")),
        comment="One mail of the user's inbox and the group it is in; kept two weeks.",
    )
    op.create_index("ix_sorted_mail_user_id_received_at", "sorted_mail", ["user_id", "received_at"])
    op.create_index(
        "ix_sorted_mail_user_id_question",
        "sorted_mail",
        ["user_id", "question"],
        postgresql_where=sa.text("question IS NOT NULL AND answered_at IS NULL"),
    )
    op.create_index("ix_sorted_mail_created_at", "sorted_mail", ["created_at"])
    op.create_index("ix_sorted_mail_account_id", "sorted_mail", ["account_id"])
    op.execute(touch_trigger("sorted_mail"))
    op.create_table(
        "reply_habits",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column(
            "streak",
            sa.Integer(),
            server_default="0",
            nullable=False,
            comment="Yeses in a row with no word changed",
        ),
        sa.Column("is_auto", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("auto_sent", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "declined_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="They said no to it, so it is not offered again",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.CheckConstraint(f"kind IN ({_REPLY_KINDS})", name=op.f("reply_habits_kind_check")),
        sa.CheckConstraint(
            "streak >= 0 AND auto_sent >= 0", name=op.f("reply_habits_counted_check")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("reply_habits_user_id_fkey"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", "kind", name=op.f("reply_habits_pkey")),
        comment="How a user takes one kind of reply GAIA writes, and whether it sends those by itself.",
    )
    op.execute(touch_trigger("reply_habits"))
    op.add_column(
        "task_asks",
        sa.Column(
            "reply_kind",
            sa.Text(),
            nullable=True,
            comment="What the reply does, so yeses to the same kind can be counted",
        ),
    )
    op.create_check_constraint(
        op.f("task_asks_reply_kind_check"), "task_asks", f"reply_kind IN ({_REPLY_KINDS})"
    )
    _admit((*_SOURCES, "mail_question"))


def downgrade() -> None:
    op.execute("DELETE FROM tasks WHERE external_ref_source = 'mail_question'")
    _admit(_SOURCES)
    op.drop_column("task_asks", "reply_kind")
    op.drop_table("reply_habits")
    op.drop_table("sorted_mail")


def _admit(sources: Sequence[str]) -> None:
    listed = ", ".join(f"'{source}'" for source in sorted(sources))
    op.execute(
        "-- squawk-ignore ban-drop-constraint\n"
        "ALTER TABLE tasks DROP CONSTRAINT tasks_external_ref_source_check"
    )
    op.create_check_constraint(
        op.f("tasks_external_ref_source_check"), "tasks", f"external_ref_source IN ({listed})"
    )
