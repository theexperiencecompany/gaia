"""Keep what each task has ready for the user to say yes to, and send a mail only once they did.

Revision ID: 0058_task_asks
Revises: 0057_playbooks_from_runs
Create Date: 2026-12-25
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.db.tables.touch import touch_trigger

revision: str = "0058_task_asks"
down_revision: str | Sequence[str] | None = "0057_playbooks_from_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EFFECTS = (
    "account_deletion",
    "account_deletion_email",
    "apple_ended_email",
    "email",
    "inbox_desk_provision",
    "paid_person_sync",
    "provider_account_revoke",
    "seller_overlap",
    "subscription_welcome_email",
    "subscription_workflow_sync",
    "support_emails",
    "task_asks",
    "task_held_results",
    "task_listener",
    "task_message",
    "task_offer",
    "task_reminder",
    "task_run",
    "tell",
)


def upgrade() -> None:
    op.create_table(
        "task_asks",
        sa.Column("task_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column(
            "happened",
            sa.Text(),
            nullable=True,
            comment="One sentence on what happened, as a list shows it",
        ),
        sa.Column(
            "question",
            sa.Text(),
            nullable=False,
            comment="What the user is asked about it, in a few words",
        ),
        sa.Column(
            "because",
            sa.Text(),
            nullable=True,
            comment="Why GAIA wrote or asks it this way; NULL when that is plain",
        ),
        sa.Column(
            "mail",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="The mail it is about as it came in; NULL when it is about none",
        ),
        sa.Column(
            "facts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
            comment="What in the ask the user can check, each with the words it was read in, read whole",
        ),
        sa.Column(
            "draft",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="The mail that goes out on a yes, as it is shown; NULL when the question is all "
            "that is asked",
        ),
        sa.Column(
            "result",
            sa.Text(),
            nullable=True,
            comment="What GAIA made, as it told the user; NULL unless all that is asked is to read it",
        ),
        sa.Column(
            "found",
            sa.Text(),
            nullable=True,
            comment="What GAIA has or did before it stopped to ask, as markdown",
        ),
        sa.Column(
            "options",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
            comment="The answers to pick from with what tells each apart, read whole",
        ),
        sa.Column(
            "takes_minutes",
            sa.Integer(),
            nullable=True,
            comment="How long the thing takes, when the answer is a time for it in the user's calendar",
        ),
        sa.Column(
            "files",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
            comment="What GAIA made that is looked at with it, each with where it is kept, read whole",
        ),
        sa.Column(
            "answered",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
            comment="What the user answered to earlier questions of the task, as steps, oldest first",
        ),
        sa.Column(
            "commits",
            sa.Boolean(),
            server_default="false",
            nullable=False,
            comment="Whether a yes agrees to or promises something in the user's name",
        ),
        sa.Column(
            "send_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="The user said yes: the draft goes out then unless taken back",
        ),
        sa.Column(
            "problem",
            sa.Text(),
            nullable=True,
            comment="Why the last yes did not go out, as the user reads it",
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint("happened <> ''", name=op.f("task_asks_happened_nonblank_check")),
        sa.CheckConstraint("question <> ''", name=op.f("task_asks_question_nonblank_check")),
        sa.CheckConstraint(
            "send_at IS NULL OR draft IS NOT NULL", name=op.f("task_asks_sends_a_draft_check")
        ),
        sa.CheckConstraint(
            "result IS NULL OR draft IS NULL", name=op.f("task_asks_reads_or_sends_check")
        ),
        sa.CheckConstraint("takes_minutes > 0", name=op.f("task_asks_takes_time_check")),
        sa.ForeignKeyConstraint(
            ["task_id", "user_id"],
            ["tasks.id", "tasks.user_id"],
            name=op.f("task_asks_task_id_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("task_asks_user_id_fkey"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("task_id", name=op.f("task_asks_pkey")),
        comment="What GAIA prepared for the user to say yes to on a task, in the words every surface "
        "shows.",
    )
    op.create_index("ix_task_asks_user_id_task_id", "task_asks", ["user_id", "task_id"])
    op.execute(touch_trigger("task_asks"))
    op.create_table(
        "put_off_asks",
        sa.Column("task_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column(
            "asked",
            sa.Text(),
            nullable=False,
            comment="A digest of what was put off: anything else the task asks shows at once",
        ),
        sa.Column("until", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint("asked <> ''", name=op.f("put_off_asks_asked_nonblank_check")),
        sa.ForeignKeyConstraint(
            ["task_id", "user_id"],
            ["tasks.id", "tasks.user_id"],
            name=op.f("put_off_asks_task_id_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("put_off_asks_user_id_fkey"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("task_id", name=op.f("put_off_asks_pkey")),
        comment="An ask the user wants to hear again later. It is left out until then, and gone "
        "once it was told again.",
    )
    op.create_index("ix_put_off_asks_user_id_task_id", "put_off_asks", ["user_id", "task_id"])
    op.create_index("ix_put_off_asks_until", "put_off_asks", ["until"])
    _admit((*_EFFECTS, "task_draft_send"))


def downgrade() -> None:
    op.execute("DELETE FROM outbox WHERE effect = 'task_draft_send'")
    _admit(_EFFECTS)
    op.drop_table("put_off_asks")
    op.drop_table("task_asks")


def _admit(effects: Sequence[str]) -> None:
    listed = ", ".join(f"'{effect}'" for effect in sorted(effects))
    op.execute(
        "-- squawk-ignore ban-drop-constraint\nALTER TABLE outbox DROP CONSTRAINT outbox_effect_check"
    )
    op.create_check_constraint(op.f("outbox_effect_check"), "outbox", f"effect IN ({listed})")
