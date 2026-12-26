"""Hold the user's answer to an approval or a question for a moment, and keep what else a question may get.

Revision ID: 0059_answers_held
Revises: 0058_watches_that_prove
Create Date: 2026-12-25
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0059_answers_held"
down_revision: str | Sequence[str] | None = "0058_watches_that_prove"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: What holds an answer: a call GAIA stopped at, and a question it asked.
_ANSWERED = ("approval_ledger", "waits")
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
    "task_draft_send",
    "task_held_results",
    "task_listener",
    "task_message",
    "task_offer",
    "task_reminder",
    "task_run",
    "tell",
)


def upgrade() -> None:
    for table in _ANSWERED:
        op.add_column(
            table,
            sa.Column(
                "answer_at",
                sa.DateTime(timezone=True),
                nullable=True,
                comment="The user answered it on its task: the answer counts from then unless taken back",
            ),
        )
    op.add_column(
        "waits",
        sa.Column(
            "answer_by",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="The answer is no use after this; NULL when it can wait",
        ),
    )
    op.add_column(
        "waits",
        sa.Column(
            "pick_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Unanswered by then, GAIA picks for the user and asks for one yes; NULL once it did",
        ),
    )
    op.add_column(
        "waits",
        sa.Column(
            "asked_back",
            sa.Text(),
            nullable=True,
            comment="What the user asked back in place of an answer, while GAIA looks into it",
        ),
    )
    # New and empty, so nothing is locked for long.
    op.create_index(
        "ix_waits_pick_at", "waits", ["pick_at"], postgresql_where=sa.text("pick_at IS NOT NULL")
    )
    _admit((*_EFFECTS, "approval_answer", "question_answer"))


def downgrade() -> None:
    op.execute("DELETE FROM outbox WHERE effect IN ('approval_answer', 'question_answer')")
    _admit(_EFFECTS)
    op.drop_index("ix_waits_pick_at", table_name="waits")
    for name in ("asked_back", "pick_at", "answer_by"):
        op.drop_column("waits", name)
    for table in _ANSWERED:
        op.drop_column(table, "answer_at")


def _admit(effects: Sequence[str]) -> None:
    listed = ", ".join(f"'{effect}'" for effect in sorted(effects))
    op.execute(
        "-- squawk-ignore ban-drop-constraint\nALTER TABLE outbox DROP CONSTRAINT outbox_effect_check"
    )
    op.create_check_constraint(op.f("outbox_effect_check"), "outbox", f"effect IN ({listed})")
