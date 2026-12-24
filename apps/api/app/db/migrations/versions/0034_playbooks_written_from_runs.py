"""Write a task's playbook from its runs, by the words they were for, and count the ones that broke.

A run says which words it ran for. Playbooks lose the two counters of an agent mending them, since
it no longer does, and get one of how many in a row broke. The calls with which past runs decided
on a playbook go from their records: a run's steps are what it did for the task.

Revision ID: 0034_playbooks_from_runs
Revises: 0033_no_sources_file
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0034_playbooks_from_runs"
down_revision: str | Sequence[str] | None = "0033_no_sources_file"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MODES = ("agent", "job", "replay", "replay_fallback", "system")
_REASONS = (
    "lookup_failed",
    "no_playbook",
    "playbook_broken",
    "replay_stopped",
    "replay_suspect",
    "several_events",
    "stale_workflow_hash",
    "stopped_by_user",
    "wait_met",
    "workflow_hash_match",
)
#: What the agent decided on a playbook with, during a run.
_DECIDED_WITH = "('read_run_record', 'read_playbook', 'write_playbook', 'decline_playbook', 'disable_playbook')"


_STEPS_ARE = "The written steps (tool, for_each and pick union, nested), replaced whole per revision"
_STEPS_WERE = "The authored steps (tool and for_each union, nested), replaced whole per revision"


def upgrade() -> None:
    op.alter_column("playbooks", "steps", comment=_STEPS_ARE, existing_comment=_STEPS_WERE)
    op.add_column(
        "playbooks", sa.Column("breaks", sa.Integer(), server_default="0", nullable=False)
    )
    _breaking("ban-drop-column", "ALTER TABLE playbooks DROP COLUMN suspect_streak")
    _breaking("ban-drop-column", "ALTER TABLE playbooks DROP COLUMN heal_attempts")
    op.add_column(
        "task_runs",
        sa.Column(
            "task_hash",
            sa.Text(),
            nullable=True,
            comment="The words of a repeating task the run did whole; its playbook is written from runs "
        "that share them",
        ),
    )
    _drop_checks()
    op.execute("UPDATE task_runs SET run_mode = 'agent' WHERE run_mode = 'heal'")
    op.execute(
        "UPDATE task_runs SET playbook_reason = 'playbook_broken'"
        " WHERE playbook_reason IN ('heal', 'heal_attempts_exhausted')"
    )
    _checks(_MODES, _REASONS)
    op.execute(
        "UPDATE task_runs SET trace = coalesce("
        "(SELECT jsonb_agg(call ORDER BY n) FROM jsonb_array_elements(trace) WITH ORDINALITY"
        f" AS calls (call, n) WHERE call ->> 'tool_name' NOT IN {_DECIDED_WITH}), '[]')"
        " WHERE EXISTS (SELECT 1 FROM jsonb_array_elements(trace) AS call"
        f" WHERE call ->> 'tool_name' IN {_DECIDED_WITH})"
    )


def downgrade() -> None:
    op.alter_column("playbooks", "steps", comment=_STEPS_WERE, existing_comment=_STEPS_ARE)
    _drop_checks()
    op.execute(
        "UPDATE task_runs SET playbook_reason = 'heal' WHERE playbook_reason = 'playbook_broken'"
    )
    _checks((*_MODES, "heal"), (*_REASONS, "heal", "heal_attempts_exhausted"))
    _breaking("ban-drop-column", "ALTER TABLE task_runs DROP COLUMN task_hash")
    for column in ("suspect_streak", "heal_attempts"):
        op.add_column(
            "playbooks", sa.Column(column, sa.Integer(), server_default="0", nullable=False)
        )
    _breaking("ban-drop-column", "ALTER TABLE playbooks DROP COLUMN breaks")
    # A step the release before knows no shape of would fail its every replay.
    op.execute(
        "DELETE FROM playbooks WHERE EXISTS (SELECT 1 FROM jsonb_array_elements(steps) AS step"
        " WHERE step ? 'pick' OR step ? 'when')"
    )


def _breaking(rule: str, statement: str) -> None:
    """Run a change squawk flags for old clients: the code that read it ships with this revision."""
    op.execute(f"-- squawk-ignore {rule}\n{statement}")


def _drop_checks() -> None:
    for column in ("run_mode", "playbook_reason"):
        _breaking(
            "ban-drop-constraint", f"ALTER TABLE task_runs DROP CONSTRAINT task_runs_{column}_check"
        )


def _checks(modes: Sequence[str], reasons: Sequence[str]) -> None:
    for column, values in (("run_mode", modes), ("playbook_reason", reasons)):
        listed = ", ".join(f"'{value}'" for value in sorted(values))
        op.create_check_constraint(
            op.f(f"task_runs_{column}_check"), "task_runs", f"{column} IN ({listed})"
        )
