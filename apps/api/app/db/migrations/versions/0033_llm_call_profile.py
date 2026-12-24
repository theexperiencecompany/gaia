"""Label every model call with its job and step, and record what its input was made of.

Revision ID: 0033_llm_call_profile
Revises: 0032_push_token_phone_index
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

_JOBS = (
    "'app_setup', 'brief', 'chat', 'email_thread', 'event_gate', 'inbox_desk', 'indexing', "
    "'meeting_prep', 'memory', 'onboarding', 'search', 'todo', 'unattributed', 'workflow'"
)
_STEPS = (
    "'artifact', 'digest', 'embedding', 'fold', 'follow_ups', 'image', 'judge', 'one_shot', "
    "'reply', 'tool_step', 'transcription', 'unattributed', 'vision'"
)
_CACHE_BREAKS = (
    "'expired', 'first_call', 'history_rewritten', 'key_changed', 'provider_miss', 'tools_changed'"
)
_COST_SOURCES_BEFORE = "'provider', 'table'"
_COST_SOURCES_AFTER = "'estimated', 'provider', 'table', 'unpriced'"
_ERROR_FAMILIES_BEFORE = (
    "'invalid_request', 'no_usage', 'other', 'provider_unavailable', 'rate_limit', 'timeout'"
)
_ERROR_FAMILIES_AFTER = (
    "'cancelled', 'invalid_request', 'no_usage', 'other', 'provider_unavailable', 'rate_limit', "
    "'timeout'"
)

revision: str = "0033_llm_call_profile"
down_revision: str | Sequence[str] | None = "0032_push_token_phone_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _add_check(column: str, values: str) -> None:
    op.create_check_constraint(
        op.f(f"llm_calls_{column}_check"), "llm_calls", f"{column} IN ({values})"
    )


def _set_check(column: str, values: str) -> None:
    """Replace a column's CHECK with one over values, in the same transaction, so no write sees neither."""
    op.execute(
        "-- squawk-ignore ban-drop-constraint\n"
        f"ALTER TABLE llm_calls DROP CONSTRAINT llm_calls_{column}_check"
    )
    _add_check(column, values)


def upgrade() -> None:
    op.add_column("llm_calls", sa.Column("job", sa.Text(), nullable=True))
    op.add_column("llm_calls", sa.Column("step", sa.Text(), nullable=True))
    op.add_column(
        "llm_calls",
        sa.Column("cache_write_tokens", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column("llm_calls", sa.Column("tool_schema_tokens", sa.Integer(), nullable=True))
    op.add_column("llm_calls", sa.Column("static_prompt_tokens", sa.Integer(), nullable=True))
    op.add_column("llm_calls", sa.Column("new_content_tokens", sa.Integer(), nullable=True))
    op.add_column("llm_calls", sa.Column("cache_break", sa.Text(), nullable=True))
    _add_check("job", _JOBS)
    _add_check("step", _STEPS)
    _add_check("cache_break", _CACHE_BREAKS)
    _set_check("cost_source", _COST_SOURCES_AFTER)
    _set_check("error_family", _ERROR_FAMILIES_AFTER)


def downgrade() -> None:
    # Rows the older vocabulary cannot hold keep their counts under its nearest word.
    op.execute(
        "UPDATE llm_calls SET cost_source = 'table' WHERE cost_source IN ('estimated', 'unpriced')"
    )
    op.execute("UPDATE llm_calls SET error_family = 'other' WHERE error_family = 'cancelled'")
    _set_check("error_family", _ERROR_FAMILIES_BEFORE)
    _set_check("cost_source", _COST_SOURCES_BEFORE)
    for column in (
        "cache_break",
        "new_content_tokens",
        "static_prompt_tokens",
        "tool_schema_tokens",
        "cache_write_tokens",
        "step",
        "job",
    ):
        op.drop_column("llm_calls", column)
