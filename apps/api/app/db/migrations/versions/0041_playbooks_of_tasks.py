"""Give each playbook to the task its workflow became.

A playbook whose workflow did not become a task, or was edited since it was written, is dropped:
the next run writes a new one. The hash is worked out again, over what a task asks for.

Revision ID: 0041_playbooks_of_tasks
Revises: 0040_fill_tasks
Create Date: 2026-12-22
"""

from collections.abc import Sequence
import hashlib
import json

from alembic import context, op
import sqlalchemy as sa

revision: str = "0041_playbooks_of_tasks"
down_revision: str | Sequence[str] | None = "0040_fill_tasks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_WRITTEN_FOR = sa.text("""
SELECT p.playbook_id, p.workflow_hash, w.prompt, t.title, t.body,
       coalesce((SELECT jsonb_agg(jsonb_build_object('id', s.id, 'title', s.title, 'category', s.category,
                                                     'description', s.description) ORDER BY s.position)
                 FROM workflow_steps s WHERE s.workflow_id = w.id), '[]'::jsonb) AS steps
FROM playbooks p
JOIN workflows w ON w.id = p.workflow_id AND w.user_id = p.user_id
JOIN tasks t ON t.id = p.workflow_id AND t.user_id = p.user_id
""")


def upgrade() -> None:
    if context.is_offline_mode():
        # A written script reads no rows to work the hashes out from.
        op.execute("DELETE FROM playbooks")
    else:
        _keep_the_current_ones()
    _belong_to("workflow", "task")


def _keep_the_current_ones() -> None:
    """Drop the playbooks no task goes with and write the others' hashes again."""
    connection = op.get_bind()
    kept = {
        row.playbook_id: _hash([row.title, row.body or ""], ensure_ascii=False)
        for row in connection.execute(_WRITTEN_FOR)
        if row.workflow_hash
        == _hash({"prompt": row.prompt, "steps": row.steps}, ensure_ascii=True)
    }
    connection.execute(
        sa.text("DELETE FROM playbooks WHERE NOT (playbook_id = ANY (:kept))"),
        {"kept": sorted(kept)},
    )
    for playbook_id, digest in kept.items():
        connection.execute(
            sa.text("UPDATE playbooks SET workflow_hash = :digest WHERE playbook_id = :id"),
            {"digest": digest, "id": playbook_id},
        )


def downgrade() -> None:
    # Its hash now covers a task's words, so the old engine would drop each one as stale.
    op.execute("DELETE FROM playbooks")
    _belong_to("task", "workflow")


def _hash(asked: object, *, ensure_ascii: bool) -> str:
    said = json.dumps(asked, sort_keys=True, separators=(",", ":"), ensure_ascii=ensure_ascii)
    return hashlib.sha256(said.encode()).hexdigest()


def _breaking(rule: str, statement: str) -> None:
    """Run a change squawk flags for old clients: the code that read it ships with this revision."""
    op.execute(f"-- squawk-ignore {rule}\n{statement}")


def _belong_to(before: str, after: str) -> None:
    """Point playbooks at the after table's rows, under after's names."""
    _breaking(
        "ban-drop-constraint",
        f"ALTER TABLE playbooks DROP CONSTRAINT playbooks_{before}_id_user_id_fkey",
    )
    for column in ("id", "hash"):
        _breaking(
            "renaming-column",
            f"ALTER TABLE playbooks RENAME COLUMN {before}_{column} TO {after}_{column}",
        )
    for name in ("id_user_id_key", "id_not_null", "hash_not_null"):
        _breaking(
            "renaming-object",
            f"ALTER TABLE playbooks RENAME CONSTRAINT playbooks_{before}_{name}"
            f" TO playbooks_{after}_{name}",
        )
    op.create_foreign_key(
        op.f(f"playbooks_{after}_id_user_id_fkey"),
        "playbooks",
        f"{after}s",
        [f"{after}_id", "user_id"],
        ["id", "user_id"],
        ondelete="CASCADE",
    )
