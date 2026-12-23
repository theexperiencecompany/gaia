"""Tables nothing reads any more, kept in the database so a release can be rolled back.

Tasks replaced todos, projects, reminders and workflows (migrations 0025 to 0028). The release
after that one drops these. row_changes was the way back to Mongo, which ended there too.
"""

from typing import Final

RETIRED_TABLES: Final = frozenset(
    {
        "canvas_embeddings",
        "projects",
        "reminders",
        "row_changes",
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
    }
)
