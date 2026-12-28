"""The temporary change log that lets a cutover roll back to Mongo: dropped with Mongo.

Every table moved from a Mongo collection carries a trigger that logs, per inserted, updated
or deleted row, the Mongo document the row is part of: its own id, or for a table split out of
a document, the parent's key (MONGO_DOCUMENT_ID). Export-back reads only this log, so a write
to any row of a document marks that document, whether or not the parent row changed.
"""

from datetime import datetime

from sqlalchemy import BigInteger, Identity, Index, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped

from app.db.postgresql import Base
from app.db.tables.column_kinds import Reader, own_handle, recorded_fact
from app.db.tables.columns import AwareDateTime, mapped_column
from app.db.timeline_rules import NotRecorded
from app.db.typed_sql import typed_sql

LOG_CHANGE = "rollback_log_change"

#: Each Mongo-born table and the column naming the Mongo document its row belongs to: the
#: row's own id, or for a table split out of a document, the parent document's key.
MONGO_DOCUMENT_ID: dict[str, str] = {
    "users": "id",
    "user_onboarding": "user_id",
    "user_onboarding_steps": "user_id",
    "user_standing_permissions": "user_id",
    "user_hil_tool_overrides": "user_id",
    "user_nurture_events": "user_id",
    "user_platform_links": "user_id",
    "auth_credentials": "user_id",
    "auth_invites": "id",
    "pending_platform_registrations": "id",
    "device_tokens": "token",
    "user_instructions": "id",
    "instance_settings": "key",
    "conversations": "conversation_id",
    "conversation_entries": "id",
    "bot_sessions": "id",
    "bot_session_owed_reactions": "session_id",
    "approval_ledger": "approval_id",
    "projects": "id",
    "todos": "id",
    "todo_subtasks": "todo_id",
    "todo_references": "todo_id",
    "todo_inbox_desk_accounts": "todo_id",
    "todo_inbox_desk_questions": "todo_id",
    "todo_trigger_subscriptions": "todo_id",
    "todo_watch_gate_skips": "todo_id",
    "todo_watch_repeat_claims": "todo_id",
    "notes": "id",
    "reminders": "id",
    "calendar": "user_id",
    "workflows": "id",
    "workflow_steps": "workflow_id",
    "workflow_gate_skips": "workflow_id",
    "workflow_executions": "execution_id",
    "playbooks": "playbook_id",
    "waits": "id",
    "skills": "id",
    "hil_tool_risk": "id",
    "tool_read_only_verdicts": "id",
    "tool_output_shapes": "id",
    "briefings": "id",
    "briefing_state": "user_id",
    "briefing_state_shuffle_bags": "user_id",
    "pending_brief_items": "id",
    "scout_recipes": "id",
    "scouts": "id",
    "signal_memory": "id",
    "email_verdicts": "message_id",
    "subscription_plans": "id",
    "subscriptions": "id",
    "checkout_sessions": "id",
    "processed_webhooks": "webhook_id",
    "llm_calls": "id",
    "usage_snapshots": "id",
    "integrations": "integration_id",
    "integration_tools": "integration_id",
    "user_integrations": "integration_id",
    "user_integration_accounts": "integration_id",
    "provider_credentials": "provider",
    "composio_toolkits": "slug",
    "files": "file_id",
    "artifacts": "id",
    "short_links": "slug",
    "link_reports": "id",
    "search_urls": "url",
    "support_requests": "id",
    "notifications": "notification_id",
    "notification_channels": "notification_id",
    "browser_profiles": "id",
    "browser_tasks": "id",
    "e2b_sandboxes": "user_id",
}

# An UPDATE logs the old row's document too, so a row moved to another document marks both;
# ON CONFLICT folds every write to one document in one transaction into one entry.
CREATE_FUNCTIONS: tuple[str, ...] = (
    """
    CREATE FUNCTION rollback_log_change() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
    BEGIN
        IF public.row_triggers_suspended() THEN
            RETURN NULL;
        END IF;
        INSERT INTO public.row_changes (table_name, id, user_id, changed_at)
        SELECT TG_TABLE_NAME, written ->> TG_ARGV[0], written ->> 'user_id', now()
        FROM unnest(ARRAY[to_jsonb(OLD), to_jsonb(NEW)]) AS written
        WHERE written IS NOT NULL
        ON CONFLICT DO NOTHING;
        RETURN NULL;
    END
    $$
    """,
    "COMMENT ON FUNCTION rollback_log_change() IS "
    "'Writes a row_changes entry naming the Mongo document of each written row, "
    "so a cutover can roll back to Mongo'",
)
DROP_FUNCTIONS: tuple[str, ...] = (f"DROP FUNCTION {LOG_CHANGE}()",)


class RowChangeRow(Base):
    """A Mongo document one of whose rows was written since cutover: its table, the id, and when."""

    __tablename__ = "row_changes"
    timeline = NotRecorded("the rollback log")

    #: A surrogate key: user_id is NULL for ownerless documents, so it cannot be in a primary key.
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    table_name: Mapped[str] = mapped_column(Text, nullable=False)
    id: Mapped[str] = mapped_column(Text, nullable=False)
    #: The written row's owner, where it has one: with id, the key of a document keyed per user.
    user_id: Mapped[str | None] = mapped_column(Text, **own_handle())
    changed_at: Mapped[datetime] = mapped_column(
        AwareDateTime(),
        nullable=False,
        server_default=typed_sql(func.now()),
        **recorded_fact(Reader.EXPORT_BACK),
    )

    __table_args__ = (
        # With the owner, so two users' documents sharing an id in one transaction both log.
        UniqueConstraint(
            "table_name", "id", "user_id", "changed_at", postgresql_nulls_not_distinct=True
        ),
        Index("ix_row_changes_changed_at", "changed_at"),
    )


def attach_trigger(table: str, document_id_column: str = "id") -> str:
    """Return the DDL that puts the change log on table; the column holds the Mongo document id."""
    return (
        f"CREATE TRIGGER {LOG_CHANGE} AFTER INSERT OR UPDATE OR DELETE ON {table} "
        f"FOR EACH ROW EXECUTE FUNCTION {LOG_CHANGE}('{document_id_column}')"
    )


def detach_trigger(table: str) -> str:
    """Return the DDL that removes the change log from table."""
    return f"DROP TRIGGER {LOG_CHANGE} ON {table}"
