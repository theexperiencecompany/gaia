"""Index traced workflow runs and cover a user's LLM cost total.

Measured on the practice copy: find_recent_with_trace walked a busy workflow's 20k untraced
runs (16-50 ms, 1.3 ms with the index); cost_since read the heap for each call row.

Revision ID: 0004_run_and_cost_indexes
Revises: 0003_drop_redundant_memory_index
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

from app.db.tables.automation import TRACED_RUN

revision: str = "0004_run_and_cost_indexes"
down_revision: str | Sequence[str] | None = "0003_drop_redundant_memory_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_workflow_executions_with_trace",
        "workflow_executions",
        ["workflow_id", "user_id", sa.text("started_at DESC")],
        postgresql_where=sa.text(TRACED_RUN),
    )
    op.drop_index("ix_llm_calls_user_id_created_at", table_name="llm_calls")
    op.create_index(
        "ix_llm_calls_user_id_created_at",
        "llm_calls",
        ["user_id", "created_at"],
        postgresql_include=["cost_usd"],
    )


def downgrade() -> None:
    op.drop_index("ix_llm_calls_user_id_created_at", table_name="llm_calls")
    op.create_index("ix_llm_calls_user_id_created_at", "llm_calls", ["user_id", "created_at"])
    op.drop_index("ix_workflow_executions_with_trace", table_name="workflow_executions")
