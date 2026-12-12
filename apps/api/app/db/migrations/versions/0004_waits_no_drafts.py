"""Drop the workflow-draft waits and question numbers: a drafted workflow is created by approving it.

Revision ID: 0004_waits_no_drafts
Revises: 0003_upgrade_steps
Create Date: 2026-12-12
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0004_waits_no_drafts"
down_revision: str | Sequence[str] | None = "0003_upgrade_steps"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SUBJECT_SHAPE = (
    "num_nonnulls(subject_integration_id, subject_workflow_id, subject_conversation_id) = 1 "
    "AND (condition = 'integration_connected' OR subject_integration_id IS NULL) "
    "AND (condition = 'workflow_trigger_configured' OR subject_workflow_id IS NULL) "
    "AND (condition = 'question_answered' OR subject_conversation_id IS NULL)"
)
_SUBJECT_SHAPE_WITH_DRAFTS = (
    "num_nonnulls(subject_integration_id, subject_workflow_id, subject_draft_id, "
    "subject_conversation_id) = 1 "
    "AND (condition = 'integration_connected' OR subject_integration_id IS NULL) "
    "AND (condition = 'workflow_trigger_configured' OR subject_workflow_id IS NULL) "
    "AND (condition = 'draft_trigger_configured' OR subject_draft_id IS NULL) "
    "AND (condition = 'question_answered' OR subject_conversation_id IS NULL)"
)
_KEY_COLUMNS = [
    "user_id",
    "condition",
    "subject_integration_id",
    "subject_workflow_id",
    "subject_conversation_id",
    "waiter",
    "waiter_conversation_id",
    "waiter_todo_id",
    "waiter_workflow_id",
]


def upgrade() -> None:
    # Nothing resumes a draft's waiter any more: the approval that creates the workflow does.
    op.execute("DELETE FROM waits WHERE condition = 'draft_trigger_configured'")
    op.drop_constraint("waits_key", "waits", type_="unique")
    op.drop_constraint(op.f("waits_subject_shape_check"), "waits", type_="check")
    op.drop_constraint(op.f("waits_condition_check"), "waits", type_="check")
    op.drop_index("ix_waits_user_id_subject_draft_id", table_name="waits")
    op.drop_column("waits", "subject_draft_id")
    op.drop_column("waits", "number")
    op.create_check_constraint(
        op.f("waits_condition_check"),
        "waits",
        "condition IN ('integration_connected', 'question_answered', 'workflow_trigger_configured')",
    )
    op.create_check_constraint(op.f("waits_subject_shape_check"), "waits", _SUBJECT_SHAPE)
    op.create_unique_constraint(
        "waits_key", "waits", _KEY_COLUMNS, postgresql_nulls_not_distinct=True
    )


def downgrade() -> None:
    op.drop_constraint("waits_key", "waits", type_="unique")
    op.drop_constraint(op.f("waits_subject_shape_check"), "waits", type_="check")
    op.drop_constraint(op.f("waits_condition_check"), "waits", type_="check")
    op.add_column("waits", sa.Column("number", sa.Integer(), nullable=True))
    op.add_column(
        "waits",
        sa.Column(
            "subject_draft_id",
            sa.Text(),
            nullable=True,
            comment="The id of a workflow draft card; those are not rows",
        ),
    )
    op.create_index(
        "ix_waits_user_id_subject_draft_id",
        "waits",
        ["user_id", "subject_draft_id"],
        unique=False,
        postgresql_where=sa.text("subject_draft_id IS NOT NULL"),
    )
    op.create_check_constraint(
        op.f("waits_condition_check"),
        "waits",
        "condition IN ('draft_trigger_configured', 'integration_connected', "
        "'question_answered', 'workflow_trigger_configured')",
    )
    op.create_check_constraint(
        op.f("waits_subject_shape_check"), "waits", _SUBJECT_SHAPE_WITH_DRAFTS
    )
    op.create_unique_constraint(
        "waits_key",
        "waits",
        [*_KEY_COLUMNS[:4], "subject_draft_id", *_KEY_COLUMNS[4:]],
        postgresql_nulls_not_distinct=True,
    )
