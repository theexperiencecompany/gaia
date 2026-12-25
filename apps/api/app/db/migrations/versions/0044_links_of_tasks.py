"""Point costs, share links, permissions, waits, chats, alerts, brief items and search at tasks.

What named a to-do or workflow that did not become a task loses the name, as when it is deleted.
A permission for one goes with it. Of a workflow's several chats only its newest knows it; going
back cannot name it on the others again. Search starts from the vectors the to-dos already had.
Nothing goes back to Mongo from here, so writes are no longer logged for it.

Revision ID: 0044_links_of_tasks
Revises: 0043_playbooks_of_tasks
Create Date: 2026-12-22
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import NamedTuple

from alembic import op
from pgvector.sqlalchemy import Vector
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.db.tables.rollback_log import CREATE_FUNCTIONS, LOG_CHANGE, MONGO_DOCUMENT_ID, attach_trigger
from app.db.tables.touch import touch_trigger

revision: str = "0044_links_of_tasks"
down_revision: str | Sequence[str] | None = "0043_playbooks_of_tasks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


class _Key(NamedTuple):
    table: str
    column: str
    parent: str
    parent_key: str = "id"


#: Each key as it was, and as it is now.
_MOVES = (
    (_Key("llm_calls", "workflow_id", "workflows"), _Key("llm_calls", "task_id", "tasks")),
    (
        _Key("llm_calls", "workflow_execution_id", "workflow_executions", "execution_id"),
        _Key("llm_calls", "task_run_id", "task_runs"),
    ),
    (_Key("short_links", "target_todo_id", "todos"), _Key("short_links", "target_task_id", "tasks")),
    (
        _Key("short_links", "target_execution_id", "workflow_executions", "execution_id"),
        _Key("short_links", "target_task_run_id", "task_runs"),
    ),
    (
        _Key("user_standing_permissions", "todo_id", "todos"),
        _Key("user_standing_permissions", "task_id", "tasks"),
    ),
)
#: The indexes named after each column, with old and new standing for its two names.
_INDEXES = {
    "llm_calls": ("ix_llm_calls_{}_user_id",),
    "short_links": (
        "ix_short_links_user_id_{}",
        "ix_short_links_user_id_{}_created_at",
    ),
    "user_standing_permissions": ("ix_user_standing_permissions_{}_user_id",),
}
#: The columns a task's one column replaced, filled with the tasks.
_OLD_NAMES = (
    _Key("conversations", "todo_id", "todos"),
    _Key("conversations", "workflow_id", "workflows"),
    _Key("notifications", "request_todo_id", "todos"),
    _Key("notifications", "request_workflow_id", "workflows"),
    _Key("notifications", "request_reminder_id", "reminders"),
    _Key("pending_brief_items", "todo_id", "todos"),
    _Key("pending_brief_items", "workflow_id", "workflows"),
)
#: An alert's details keep the key of the row they name with no value: its column holds that.
_TOLD_OF_TASKS = (
    """
    UPDATE notifications SET request_details = '{"kind": "task", "task_id": null}'
    WHERE request_details ->> 'kind' IN ('todo', 'todo_failed', 'todo_trigger_fired',
        'workflow_completed', 'workflow_failed', 'workflow_paused')
    """,
    """
    UPDATE notifications SET request_details = '{"kind": "reminder", "task_id": null}'
    WHERE request_details ->> 'kind' = 'reminder'
    """,
    """
    UPDATE notifications SET request_details = '{"kind": "tasks_paused"}'
    WHERE request_details ->> 'kind' = 'todos_paused'
    """,
    "UPDATE notifications SET request_details = NULL WHERE request_details ->> 'kind' = 'dormant_todos'",
    "UPDATE pending_brief_items SET source = 'task' WHERE source IN ('todo', 'workflow')",
    # A drafted workflow nobody answered: the tool its approval would run is gone.
    """
    UPDATE approval_ledger SET outcome = 'withdrawn', decided_at = now()
    WHERE outcome IS NULL AND tool_name = 'create_drafted_workflow'
    """,
)
_TOLD_OF_OLD = (
    """
    UPDATE notifications SET request_details = CASE
        WHEN request_reminder_id IS NOT NULL THEN '{"kind": "reminder", "reminder_id": null}'::jsonb
        WHEN request_workflow_id IS NOT NULL
            THEN '{"kind": "workflow_completed", "workflow_id": null, "conversation_id": null}'::jsonb
        ELSE '{"kind": "todo", "todo_id": null}'::jsonb END
    WHERE request_details ->> 'kind' IN ('task', 'reminder')
    """,
    """
    UPDATE notifications SET request_details = '{"kind": "todos_paused"}'
    WHERE request_details ->> 'kind' = 'tasks_paused'
    """,
    """
    UPDATE pending_brief_items SET source = CASE WHEN workflow_id IS NULL THEN 'todo' ELSE 'workflow' END
    WHERE source = 'task'
    """,
)
#: What a model call is for besides a task.
_OTHER_JOBS = (
    "app_setup",
    "brief",
    "chat",
    "email_thread",
    "event_gate",
    "inbox_desk",
    "indexing",
    "meeting_prep",
    "memory",
    "onboarding",
    "search",
    "unattributed",
)
#: What tasks took over from, kept one release so this one can be undone.
_RETIRED = (
    "canvas_embeddings",
    "projects",
    "reminders",
    "todo_embeddings",
    "todo_inbox_desk_accounts",
    "todo_inbox_desk_questions",
    "todo_references",
    "todo_subtasks",
    "todo_trigger_subscriptions",
    "todo_watch_gate_skips",
    "todo_watch_repeat_claims",
    "todos",
    "workflow_executions",
    "workflow_gate_skips",
    "workflow_steps",
    "workflows",
)
_PERMISSION_CHECK = "user_standing_permissions_task_scope_names_its_{}_check"


def upgrade() -> None:
    for before, after in _MOVES:
        _move(before, after)
    _waits_name_chats_and_tasks()
    # Each takes along every constraint and index it is part of, one of which ties a brief item's
    # old column to its old source: the columns go before the sources change.
    for column in _OLD_NAMES:
        _breaking("ban-drop-column", f"ALTER TABLE {column.table} DROP COLUMN {column.column}")
    for statement in _TOLD_OF_TASKS:
        op.execute(statement)
    _brief_items_come_from("'ask', 'task'")
    _calls_were_for(("todo", "workflow"), now=("task",))
    _rename_constraint(
        "user_standing_permissions",
        _PERMISSION_CHECK.format("todo"),
        _PERMISSION_CHECK.format("task"),
    )
    op.create_table(
        "task_embeddings",
        sa.Column("task_id", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("revision", sa.DateTime(timezone=True), nullable=False),
        sa.Column("snippet", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["task_id", "user_id"],
            ["tasks.id", "tasks.user_id"],
            name=op.f("task_embeddings_task_id_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("task_embeddings_user_id_fkey"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("task_id", "model", name=op.f("task_embeddings_pkey")),
        sa.CheckConstraint("model <> ''", name=op.f("task_embeddings_model_nonblank_check")),
        comment="A task's search vector under one model, over its words and GAIA's notes about it.\n\n"
        "revision is when what it was read from last changed: an older one never replaces a newer.",
    )
    op.create_index("ix_task_embeddings_user_model", "task_embeddings", ["user_id", "model"])
    op.create_index("ix_task_embeddings_task_id_user_id", "task_embeddings", ["task_id", "user_id"])
    op.execute(touch_trigger("task_embeddings"))
    op.execute(
        """
        INSERT INTO task_embeddings (task_id, model, user_id, revision, snippet, embedding)
        SELECT DISTINCT ON (had.todo_id, had.model)
               had.todo_id, had.model, t.user_id, t.created_at, had.snippet, had.embedding
        FROM (
            SELECT todo_id, model, snippet, embedding, 1 AS pick FROM canvas_embeddings
            UNION ALL
            SELECT e.todo_id, e.model, k.title, e.embedding, 2
            FROM todo_embeddings e JOIN tasks k ON k.id = e.todo_id
        ) had
        JOIN tasks t ON t.id = had.todo_id
        ORDER BY had.todo_id, had.model, had.pick
        """
    )
    for table in _RETIRED:
        op.execute(
            f"COMMENT ON TABLE {table} IS 'Retired: tasks holds what this did; the next release drops it'"
        )
    _breaking("ban-drop-function", f"DROP FUNCTION {LOG_CHANGE}() CASCADE")
    op.execute("COMMENT ON TABLE row_changes IS 'Retired: it led back to Mongo; the next release drops it'")
    _breaking("ban-drop-column", "ALTER TABLE user_onboarding DROP COLUMN suggested_workflows")


def downgrade() -> None:
    op.add_column(
        "user_onboarding",
        sa.Column(
            "suggested_workflows",
            postgresql.ARRAY(sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.execute("COMMENT ON TABLE row_changes IS NULL")
    for statement in CREATE_FUNCTIONS:
        op.execute(statement)
    for table, document_id_column in MONGO_DOCUMENT_ID.items():
        op.execute(attach_trigger(table, document_id_column))
    for table in _RETIRED:
        op.execute(f"COMMENT ON TABLE {table} IS NULL")
    op.drop_table("task_embeddings")
    _waits_name_all_they_did()
    _name_the_old_again()
    _rename_constraint(
        "user_standing_permissions",
        _PERMISSION_CHECK.format("task"),
        _PERMISSION_CHECK.format("todo"),
    )
    for before, after in reversed(_MOVES):
        _move(after, before)


def _breaking(rule: str, statement: str) -> None:
    """Run a change squawk flags for old clients: the code that read it ships with this revision."""
    op.execute(f"-- squawk-ignore {rule}\n{statement}")


def _move(before: _Key, after: _Key) -> None:
    """Rename a key's column and point it at its new parent, letting go of what has none there."""
    table = before.table
    _breaking(
        "ban-drop-constraint",
        f"ALTER TABLE {table} DROP CONSTRAINT {table}_{before.column}_user_id_fkey",
    )
    _breaking(
        "renaming-column", f"ALTER TABLE {table} RENAME COLUMN {before.column} TO {after.column}"
    )
    for name in _INDEXES[table]:
        _breaking(
            "renaming-object",
            f"ALTER INDEX {name.format(before.column)} RENAME TO {name.format(after.column)}",
        )
    goes_with_it = table == "user_standing_permissions"
    let_go = f"DELETE FROM {table} c" if goes_with_it else f"UPDATE {table} c SET {after.column} = NULL"
    op.execute(
        f"{let_go} WHERE c.{after.column} IS NOT NULL AND NOT EXISTS (SELECT 1 FROM {after.parent} p"
        f" WHERE p.{after.parent_key} = c.{after.column} AND p.user_id = c.user_id)"
    )
    op.create_foreign_key(
        op.f(f"{table}_{after.column}_user_id_fkey"),
        table,
        after.parent,
        [after.column, "user_id"],
        [after.parent_key, "user_id"],
        ondelete="CASCADE" if goes_with_it else f"SET NULL ({after.column})",
    )


def _name_the_old_again() -> None:
    """Put back the columns a task's one column replaced, each naming the row the task came from."""
    for table, column, parent, _ in _OLD_NAMES:
        op.add_column(table, sa.Column(column, sa.Text(), nullable=True))
        task = "request_task_id" if table == "notifications" else "task_id"
        op.execute(
            f"UPDATE {table} c SET {column} = p.id FROM {parent} p"
            f" WHERE p.id = c.{task} AND p.user_id = c.user_id"
        )
        goes_with_it = (table, parent) == ("conversations", "todos")
        op.create_foreign_key(
            op.f(f"{table}_{column}_user_id_fkey"),
            table,
            parent,
            [column, "user_id"],
            ["id", "user_id"],
            ondelete="CASCADE" if goes_with_it else f"SET NULL ({column})",
        )
    op.create_index("ix_conversations_todo_id", "conversations", ["todo_id"])
    op.create_index(
        "ix_conversations_workflow_id_user_id", "conversations", ["workflow_id", "user_id"]
    )
    for column in ("request_todo_id", "request_workflow_id", "request_reminder_id"):
        op.create_index(
            f"ix_notifications_{column}_user_id", "notifications", [column, "user_id"]
        )
    op.create_index(
        "ix_conversations_user_id_todo_id",
        "conversations",
        ["user_id", "todo_id"],
        unique=True,
        postgresql_where=sa.text("todo_id IS NOT NULL"),
    )
    _brief_items_come_from("'ask', 'task', 'todo', 'workflow'")
    _calls_were_for(("task",), now=("todo", "workflow"))
    for statement in _TOLD_OF_OLD:
        op.execute(statement)
    for source, name in (("workflow", "from_a_workflow"), ("todo", "from_a_todo")):
        op.create_check_constraint(
            op.f(f"pending_brief_items_{source}_id_only_{name}_check"),
            "pending_brief_items",
            f"source IN ('ask', '{source}') OR {source}_id IS NULL",
        )
        op.create_index(
            f"ix_pending_brief_items_{source}_id_user_id",
            "pending_brief_items",
            [f"{source}_id", "user_id"],
            postgresql_where=sa.column(f"{source}_id").is_not(None),
        )


def _brief_items_come_from(sources: str) -> None:
    name = "pending_brief_items_source_check"
    _breaking("ban-drop-constraint", f"ALTER TABLE pending_brief_items DROP CONSTRAINT {name}")
    op.create_check_constraint(op.f(name), "pending_brief_items", f"source IN ({sources})")


def _calls_were_for(was: tuple[str, ...], *, now: tuple[str, ...]) -> None:
    """Book the model calls made for was under the first of now, and hold a call to the jobs there are now."""
    name = "llm_calls_job_check"
    _breaking("ban-drop-constraint", f"ALTER TABLE llm_calls DROP CONSTRAINT {name}")
    op.execute(f"UPDATE llm_calls SET job = '{now[0]}' WHERE job IN ({_listed(was)})")
    op.create_check_constraint(
        op.f(name), "llm_calls", f"job IN ({_listed(sorted((*_OTHER_JOBS, *now)))})"
    )


def _listed(values: Iterable[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _waits_name_chats_and_tasks() -> None:
    """Drop what a wait can no longer name; one of a to-do or workflow that is no task goes too."""
    op.execute(
        "DELETE FROM waits WHERE waiter IN ('todo', 'workflow')"
        " OR condition = 'workflow_trigger_configured'"
    )
    # Each takes along every constraint and index it is part of.
    for column in ("subject_workflow_id", "waiter_todo_id", "waiter_workflow_id"):
        _breaking("ban-drop-column", f"ALTER TABLE waits DROP COLUMN {column}")
    _shape_waits(
        {"integration_connected": "subject_integration_id", "question_answered": "subject_conversation_id"},
        {"chat": "waiter_conversation_id", "task": "waiter_task_id"},
    )


def _waits_name_all_they_did() -> None:
    for column, parent, index in (
        ("subject_workflow_id", "workflows", "ix_waits_user_id_subject_workflow_id"),
        ("waiter_todo_id", "todos", "ix_waits_user_id_waiter_todo_id"),
        ("waiter_workflow_id", "workflows", "ix_waits_user_id_waiter_workflow_id"),
    ):
        op.add_column("waits", sa.Column(column, sa.Text(), nullable=True))
        op.create_foreign_key(
            op.f(f"waits_{column}_user_id_fkey"),
            "waits",
            parent,
            [column, "user_id"],
            ["id", "user_id"],
            ondelete="CASCADE",
        )
        op.create_index(
            index, "waits", ["user_id", column], postgresql_where=sa.column(column).is_not(None)
        )
    for name in ("waits_key", "waits_subject_shape_check", "waits_waiter_shape_check"):
        _breaking("ban-drop-constraint", f"ALTER TABLE waits DROP CONSTRAINT {name}")
    _shape_waits(
        {
            "integration_connected": "subject_integration_id",
            "workflow_trigger_configured": "subject_workflow_id",
            "question_answered": "subject_conversation_id",
        },
        {
            "chat": "waiter_conversation_id",
            "todo": "waiter_todo_id",
            "workflow": "waiter_workflow_id",
            "task": "waiter_task_id",
        },
    )


def _shape_waits(subjects: Mapping[str, str], waiters: Mapping[str, str]) -> None:
    """Hold waits to these conditions and waiters, each with the column that names its row."""
    for column, named in (("condition", subjects), ("waiter", waiters)):
        listed = _listed(named)
        shape = "subject" if column == "condition" else "waiter"
        _breaking("ban-drop-constraint", f"ALTER TABLE waits DROP CONSTRAINT waits_{column}_check")
        op.create_check_constraint(op.f(f"waits_{column}_check"), "waits", f"{column} IN ({listed})")
        op.create_check_constraint(
            op.f(f"waits_{shape}_shape_check"),
            "waits",
            f"num_nonnulls({', '.join(named.values())}) = 1 AND "
            + " AND ".join(f"({column} = '{value}' OR {key} IS NULL)" for value, key in named.items()),
        )
    op.create_unique_constraint(
        op.f("waits_key"),
        "waits",
        ["user_id", "condition", *subjects.values(), "waiter", *waiters.values()],
        postgresql_nulls_not_distinct=True,
    )


def _rename_constraint(table: str, before: str, after: str) -> None:
    _breaking("renaming-object", f"ALTER TABLE {table} RENAME CONSTRAINT {before} TO {after}")
