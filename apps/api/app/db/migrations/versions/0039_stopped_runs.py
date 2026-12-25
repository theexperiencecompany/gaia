"""Record a workflow run the user stopped as stopped, not as a failure or a success.

Runs stopped before this stay as they were recorded: nothing on the row tells a stop from a failure.

Revision ID: 0039_stopped_runs
Revises: 0038_email_topics
Create Date: 2026-12-25
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0039_stopped_runs"
down_revision: str | Sequence[str] | None = "0038_email_topics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "workflow_executions"
_STATUS = "workflow_executions_status_check"
_END_REASON = "workflow_executions_end_reason_check"
_STOPPED = "workflow_executions_stopped_only_by_user_check"
_REASONS = (
    "'agent_error', 'awaiting_answer', 'cost_budget', 'interrupted', 'not_connected',"
    " 'onboarding_incomplete', 'overlapped', 'owner_dormant', 'playbook_fallback_failed',"
    " 'quota_exhausted', "
)


def _drop(name: str) -> None:
    op.execute(f"-- squawk-ignore ban-drop-constraint\nALTER TABLE {_TABLE} DROP CONSTRAINT {name}")


def _allow(statuses: str, end_reasons: str) -> None:
    _drop(_STATUS)
    op.create_check_constraint(op.f(_STATUS), _TABLE, f"status IN ({statuses})")
    _drop(_END_REASON)
    op.create_check_constraint(op.f(_END_REASON), _TABLE, f"end_reason IN ({end_reasons})")


def upgrade() -> None:
    _allow(
        "'failed', 'running', 'skipped', 'stopped', 'success'",
        f"{_REASONS}'stopped_by_user', 'timed_out', 'unpaid'",
    )
    op.create_check_constraint(
        op.f(_STOPPED),
        _TABLE,
        "end_reason IS NULL OR (status = 'stopped') = (end_reason = 'stopped_by_user')",
    )


def downgrade() -> None:
    _drop(_STOPPED)
    # What the older build recorded a stop as.
    op.execute(
        f"UPDATE {_TABLE} SET status = 'failed', end_reason = 'agent_error'"
        " WHERE status = 'stopped'"
    )
    _allow("'failed', 'running', 'skipped', 'success'", f"{_REASONS}'timed_out', 'unpaid'")
