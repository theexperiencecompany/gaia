"""Create every table moving from Mongo, and key the tables that predate Alembic to them.

Each table moved from a Mongo collection gets the temporary rollback change-log trigger
(app/db/tables/rollback_log.py), keyed on the column that names the Mongo document a row
belongs to. A key added to a table that predates Alembic, or one whose rows the transfer
loads before the rows they name, is added NOT VALID: rows written before cutover are checked
once the transfer has loaded what they reference (VALIDATE CONSTRAINT then), and every new
write is checked now.

Revision ID: 0002_schema
Revises: 0001_baseline
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.db.tables import metadata
from app.db.tables.automation import TRACED_RUN
from app.db.tables.rollback_log import (
    CREATE_FUNCTIONS,
    DROP_FUNCTIONS,
    MONGO_DOCUMENT_ID,
    attach_trigger,
    detach_trigger,
)
from app.db.tables.touch import CREATE_TOUCH_FUNCTIONS, drop_touch_trigger, touch_trigger

revision: str = '0002_schema'
down_revision: str | Sequence[str] | None = '0001_baseline'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Extended statistics telling the planner a conversation has one owner.
ENTRY_OWNER_STATISTICS = "conversation_entries_owner_stats"
#: The tables created before Alembic whose user_id references users.
USER_OWNED_TABLES = (
    "memories",
    "memory_embeddings",
    "memory_episode_embeddings",
    "memory_episode_entries",
    "memory_conversation_chunks",
    "todo_embeddings",
    "canvas_embeddings",
    "document_embeddings",
    "memory_entities",
    "memory_graph_edges",
    "memory_episodes",
    "memory_documents",
    "bridge_devices",
    "bridge_device_mcp_servers",
    "mcp_credentials",
)
#: (table, column, comment) for the declared-kind columns of tables created before Alembic.
OLDER_COLUMN_COMMENTS: tuple[tuple[str, str, str], ...] = (
    ("bridge_devices", "platform", "Values the connect daemon defines; the set is theirs"),
    ("bridge_device_mcp_servers", "kind", "Values the connect daemon defines; the set is theirs"),
    ("memories", "forget_reason", "A label the model writes; no fixed set"),
)
#: (table, column, ON DELETE) for each key to conversations(conversation_id). A row that
#: belongs to its chat goes with it; a row that only came from a chat outlives it.
CONVERSATION_KEYS: tuple[tuple[str, str, str], ...] = (
    ("files", "conversation_id", "CASCADE"),
    ("artifacts", "conversation_id", "CASCADE"),
    ("pending_brief_items", "conversation_id", "CASCADE"),
    ("user_onboarding", "first_message_conversation_id", "SET NULL"),
    ("user_onboarding", "getting_started_conversation_id", "SET NULL"),
    ("user_onboarding", "holo_conversation_id", "SET NULL"),
    ("notifications", "request_conversation_id", "SET NULL"),
    ("notifications", "request_details_conversation_id", "SET NULL"),
    ("todos", "source_conversation_id", "SET NULL"),
    ("reminders", "source_conversation_id", "SET NULL"),
    ("workflows", "source_conversation_id", "SET NULL"),
    ("workflow_executions", "conversation_id", "SET NULL"),
    ("browser_tasks", "conversation_id", "CASCADE"),
    ("memories", "source_conversation_id", "SET NULL"),
    ("memory_conversation_chunks", "conversation_id", "CASCADE"),
)
#: (column, referenced table, referenced key) for each row a notification's details name; deleting
#: the row clears the id and keeps the notification.
NOTIFICATION_DETAIL_KEYS: tuple[tuple[str, str, str], ...] = (
    ("request_todo_id", "todos", "id"),
    ("request_workflow_id", "workflows", "id"),
    ("request_reminder_id", "reminders", "id"),
    ("request_approval_id", "approval_ledger", "approval_id"),
)
#: (table, old name, new name) for each column of a table created before Alembic that now keys
#: a conversation: memory ingestion always wrote a conversation id there, or an email's key the
#: transfer's settle step clears (app/db/tables/memory.py).
CONVERSATION_KEY_RENAMES: tuple[tuple[str, str, str], ...] = (
    ("memories", "source_id", "source_conversation_id"),
    ("memory_conversation_chunks", "source_id", "conversation_id"),
)
#: (old name, new name) for each index renamed with the column it leads with.
INDEX_RENAMES: tuple[tuple[str, str], ...] = (
    (
        "ix_memory_conversation_chunks_user_source",
        "ix_memory_conversation_chunks_user_conversation",
    ),
)
#: (table, old name, new name) for each NOT NULL constraint, which Postgres names for its column.
NOT_NULL_RENAMES: tuple[tuple[str, str, str], ...] = (
    (
        "memory_conversation_chunks",
        "memory_conversation_chunks_source_id_not_null",
        "memory_conversation_chunks_conversation_id_not_null",
    ),
)
#: (table, column, referenced table, referenced column) for each vector's key to what it embeds.
VECTOR_KEYS: tuple[tuple[str, str, str, str], ...] = (
    ("todo_embeddings", "todo_id", "todos", "id"),
    ("canvas_embeddings", "todo_id", "todos", "id"),
    ("document_embeddings", "file_id", "files", "file_id"),
)

#: The tables 0001_baseline adopted, whose rows predate this revision: a CHECK added to one is
#: NOT VALID, so it takes no long lock, and the release validates it (validate_constraints).
PREDATING_TABLES = frozenset(
    {
        "bridge_devices",
        "bridge_device_mcp_servers",
        "mcp_credentials",
        "memories",
        "memory_documents",
        "memory_entities",
        "memory_entity_links",
        "memory_episodes",
        "memory_episode_entries",
        "memory_graph_edges",
        "memory_embeddings",
        "memory_episode_embeddings",
        "memory_conversation_chunks",
        "catalog_embeddings",
        "todo_embeddings",
        "canvas_embeddings",
        "document_embeddings",
        "public_integration_embeddings",
    }
)
#: (table, column) for each text key that refuses the empty string (schema_rules adds the CHECK).
KEY_NOT_BLANK: tuple[tuple[str, str], ...] = (
    ("catalog_embeddings", "namespace"),
    ("catalog_embeddings", "model"),
    ("catalog_embeddings", "key"),
    ("deploy_steps", "name"),
    ("hil_tool_risk", "description_hash"),
    ("hil_tool_risk", "tool_name"),
    ("instance_settings", "key"),
    ("processed_webhooks", "webhook_id"),
    ("public_integration_embeddings", "integration_id"),
    ("public_integration_embeddings", "model"),
    ("row_changes", "table_name"),
    ("row_changes", "id"),
    ("row_changes", "user_id"),
    ("search_urls", "url"),
    ("tool_output_shapes", "tool_name"),
    ("tool_read_only_verdicts", "tool_hash"),
    ("auth_invites", "token_hash"),
    ("bridge_devices", "id"),
    ("briefings", "id"),
    ("browser_profiles", "domain"),
    ("checkout_sessions", "session_id"),
    ("composio_toolkits", "slug"),
    ("conversations", "conversation_id"),
    ("device_tokens", "token"),
    ("e2b_sandboxes", "sandbox_id"),
    ("email_verdicts", "message_id"),
    ("integrations", "integration_id"),
    ("memory_conversation_chunks", "id"),
    ("memory_conversation_chunks", "model"),
    ("memory_entities", "name_lower"),
    ("pending_platform_registrations", "platform_user_id"),
    ("short_links", "slug"),
    ("skills", "name"),
    ("skills", "id"),
    ("subscriptions", "dodo_subscription_id"),
    ("support_requests", "id"),
    ("support_requests", "ticket_id"),
    ("user_hil_tool_overrides", "tool_name"),
    ("user_platform_links", "platform_user_id"),
    ("workflows", "id"),
    ("approval_ledger", "approval_id"),
    ("bot_sessions", "session_key"),
    ("bridge_device_mcp_servers", "server_key"),
    ("conversation_entries", "entry_id"),
    ("files", "file_id"),
    ("files", "public_id"),
    ("integration_tools", "name"),
    ("link_reports", "reporter_key"),
    ("memory_embeddings", "model"),
    ("memory_episode_embeddings", "model"),
    ("memory_graph_edges", "relationship"),
    ("notifications", "notification_id"),
    ("playbooks", "playbook_id"),
    ("scout_recipes", "tool_fingerprint"),
    ("signal_memory", "external_id"),
    ("workflow_executions", "execution_id"),
    ("bot_session_owed_reactions", "emoji"),
    ("bot_session_owed_reactions", "message_id"),
    ("canvas_embeddings", "model"),
    ("document_embeddings", "id"),
    ("document_embeddings", "model"),
    ("todo_embeddings", "model"),
    ("todo_inbox_desk_accounts", "account"),
    ("todo_subtasks", "id"),
    ("todo_trigger_subscriptions", "id"),
    ("user_integration_accounts", "connected_account_id"),
    ("user_integration_accounts", "id"),
    ("user_standing_permissions", "id"),
)
#: (table, columns) for each foreign key whose child lookups had no index (schema_rules adds it).
FOREIGN_KEY_INDEXES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("conversations", ("workflow_id", "user_id")),
    ("memories", ("root_id", "user_id")),
    ("memories", ("parent_id", "user_id")),
    ("memories", ("source_conversation_id", "user_id")),
    ("approval_ledger", ("conversation_id", "user_id")),
    ("artifacts", ("conversation_id", "user_id")),
    ("bridge_device_mcp_servers", ("device_id", "user_id")),
    ("memory_embeddings", ("memory_id", "user_id")),
    ("memory_episode_embeddings", ("episode_id", "user_id")),
    ("memory_episode_entries", ("episode_id", "user_id")),
    ("memory_graph_edges", ("memory_id", "user_id")),
    ("notifications", ("request_conversation_id", "user_id")),
    ("notifications", ("request_details_conversation_id", "user_id")),
    ("notifications", ("request_todo_id", "user_id")),
    ("notifications", ("request_workflow_id", "user_id")),
    ("notifications", ("request_reminder_id", "user_id")),
    ("notifications", ("request_approval_id", "user_id")),
    ("pending_brief_items", ("conversation_id", "user_id")),
    ("reminders", ("source_conversation_id", "user_id")),
    ("signal_memory", ("integration_id",)),
    ("todos", ("source_conversation_id", "user_id")),
    ("todos", ("project_id", "user_id")),
    ("todos", ("parent_todo_id", "user_id")),
    ("todos", ("workflow_id", "user_id")),
    ("waits", ("subject_integration_id",)),
    ("user_integrations", ("user_id", "integration_id", "primary_account_id")),
    ("user_onboarding", ("first_message_conversation_id", "user_id")),
    ("user_onboarding", ("getting_started_conversation_id", "user_id")),
    ("user_onboarding", ("holo_conversation_id", "user_id")),
    ("workflow_executions", ("conversation_id", "user_id")),
    ("workflow_executions", ("playbook_id", "user_id")),
    ("workflow_executions", ("notification_id", "user_id")),
    ("workflows", ("source_conversation_id", "user_id")),
    ("canvas_embeddings", ("todo_id", "user_id")),
    ("document_embeddings", ("file_id", "user_id")),
    ("scouts", ("integration_id",)),
    ("todo_embeddings", ("todo_id", "user_id")),
)


#: The tables this revision creates with updated_at; each gets the touch trigger.
TABLES_WITH_UPDATED_AT = (
    "approval_ledger",
    "artifacts",
    "auth_credentials",
    "auth_invites",
    "bot_session_owed_reactions",
    "bot_sessions",
    "briefing_state",
    "briefing_state_shuffle_bags",
    "briefings",
    "browser_profiles",
    "browser_tasks",
    "calendar",
    "checkout_sessions",
    "composio_toolkits",
    "conversation_entries",
    "conversations",
    "device_tokens",
    "e2b_sandboxes",
    "email_verdicts",
    "files",
    "hil_tool_risk",
    "instance_settings",
    "integration_tools",
    "integrations",
    "link_reports",
    "llm_calls",
    "notes",
    "notification_channels",
    "notifications",
    "outbox",
    "pending_brief_items",
    "pending_platform_registrations",
    "playbooks",
    "processed_webhooks",
    "projects",
    "provider_credentials",
    "reminders",
    "scout_recipe_failures",
    "scout_recipes",
    "scouts",
    "search_urls",
    "short_links",
    "signal_memory",
    "skills",
    "subscription_plans",
    "subscriptions",
    "support_requests",
    "todo_subtasks",
    "todo_trigger_subscriptions",
    "todos",
    "tool_output_shapes",
    "tool_read_only_verdicts",
    "usage_snapshots",
    "user_instructions",
    "user_integration_accounts",
    "user_integrations",
    "user_onboarding",
    "user_hil_tool_overrides",
    "user_onboarding_steps",
    "user_platform_links",
    "user_standing_permissions",
    "users",
    "waits",
    "workflow_executions",
    "workflow_steps",
    "workflows",
)


def _on_delete(column: str, action: str) -> str:
    """SET NULL clears only the reference, so the row keeps its user_id."""
    return f"SET NULL ({column})" if action == "SET NULL" else action


def _comment_table_if_present(table: str, comment: str | None) -> sa.TextClause:
    """Comment a table a later revision may not have created yet; no inspection, so `--sql` renders it."""
    literal = "NULL" if comment is None else "'" + comment.replace("'", "''") + "'"
    return sa.text(
        f"DO $$ BEGIN IF to_regclass('{table}') IS NOT NULL THEN "
        f"COMMENT ON TABLE {table} IS {literal}; END IF; END $$".replace(":", r"\:")
    )


def _breaking(rule: str, statement: str) -> None:
    """Run a statement squawk flags for breaking old clients; the cutover ships their successors."""
    op.execute(f"-- squawk-ignore {rule}\n{statement}")


def upgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table('hil_tool_risk',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('tool_name', sa.Text(), nullable=False),
    sa.Column('description_hash', sa.Text(), nullable=False),
    sa.Column('is_destructive', sa.Boolean(), nullable=False),
    sa.Column('rationale', sa.Text(), server_default='', nullable=False),
    sa.Column('classified_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('hil_tool_risk_id_object_id_check')),
    sa.PrimaryKeyConstraint('id', name=op.f('hil_tool_risk_pkey')),
    sa.UniqueConstraint('tool_name', 'description_hash', name=op.f('hil_tool_risk_tool_name_description_hash_key'))
    )
    op.create_table('instance_settings',
    sa.Column('key', sa.Text(), nullable=False),
    sa.Column('value', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False, comment="The setting's value, shaped by its key's owner, read and written whole"),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('key', name=op.f('instance_settings_pkey'))
    )
    op.create_table('provider_credentials',
    sa.Column('provider', sa.Text(), nullable=False),
    sa.Column('data_encrypted', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("provider IN ('brave', 'cloudflare', 'cloudinary', 'composio', 'custom', 'e2b', 'exa', 'firecrawl', 'gemini', 'github', 'llamaparse', 'ollama', 'openai', 'openrouter', 'openweather', 'resend', 'searxng', 'tavily')", name=op.f('provider_credentials_provider_check')),
    sa.PrimaryKeyConstraint('provider', name=op.f('provider_credentials_pkey'))
    )
    op.create_table('row_changes',
    sa.Column('seq', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('table_name', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=True, comment="This row's own handle; it references nothing"),
    sa.Column('changed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False, comment='Recorded for analysis by the rollback export-back; the app writes it, SQL reads it'),
    sa.PrimaryKeyConstraint('seq', name=op.f('row_changes_pkey')),
    sa.UniqueConstraint('table_name', 'id', 'user_id', 'changed_at', name=op.f('row_changes_table_name_id_user_id_changed_at_key'), postgresql_nulls_not_distinct=True)
    )
    op.create_index('ix_row_changes_changed_at', 'row_changes', ['changed_at'], unique=False)
    op.create_table('search_urls',
    sa.Column('url', sa.Text(), nullable=False),
    sa.Column('title', sa.Text(), nullable=True),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('favicon', sa.Text(), nullable=True),
    sa.Column('website_name', sa.Text(), nullable=True),
    sa.Column('website_image', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("description <> ''", name=op.f('search_urls_description_nonblank_check')),
    sa.PrimaryKeyConstraint('url', name=op.f('search_urls_pkey'))
    )
    op.create_table('subscription_plans',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('dodo_product_id', sa.Text(), nullable=True, comment='An id the Dodo issues; not a row of ours'),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('plan_type', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('amount', sa.Integer(), nullable=False),
    sa.Column('currency', sa.Text(), nullable=False),
    sa.Column('duration', sa.Text(), nullable=False),
    sa.Column('max_users', sa.Integer(), nullable=True),
    sa.Column('features', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("duration IN ('monthly', 'yearly')", name=op.f('subscription_plans_duration_check')),
    sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f('subscription_plans_currency_iso_4217_check')),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('subscription_plans_id_object_id_check')),
    sa.CheckConstraint("plan_type IN ('enterprise', 'free', 'pro')", name=op.f('subscription_plans_plan_type_check')),
    sa.CheckConstraint("dodo_product_id <> ''", name=op.f('subscription_plans_dodo_product_id_nonblank_check')),
    sa.PrimaryKeyConstraint('id', name=op.f('subscription_plans_pkey'))
    )
    op.create_index('ix_subscription_plans_dodo_product_id', 'subscription_plans', ['dodo_product_id'], unique=False, postgresql_where=sa.text('dodo_product_id IS NOT NULL'))
    op.create_index('ix_subscription_plans_is_active_amount', 'subscription_plans', ['is_active', 'amount'], unique=False)
    op.create_index('ix_subscription_plans_name_duration', 'subscription_plans', ['name', 'duration'], unique=False)
    op.create_table('tool_read_only_verdicts',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('tool_hash', sa.Text(), nullable=False),
    sa.Column('classifier', sa.Text(), nullable=False),
    sa.Column('tool_name', sa.Text(), nullable=False),
    sa.Column('read_only', sa.Boolean(), nullable=False),
    sa.Column('rationale', sa.Text(), server_default='', nullable=False),
    sa.Column('classified_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("classifier ~ '^[^:]+:.+:[0-9a-f]{64}$'", name=op.f('tool_read_only_verdicts_classifier_fingerprint_check')),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('tool_read_only_verdicts_id_object_id_check')),
    sa.PrimaryKeyConstraint('id', name=op.f('tool_read_only_verdicts_pkey')),
    sa.UniqueConstraint('tool_hash', 'classifier', name=op.f('tool_read_only_verdicts_tool_hash_classifier_key'))
    )
    op.create_index('ix_tool_read_only_verdicts_classified_at', 'tool_read_only_verdicts', ['classified_at'], unique=False)
    op.create_table('users',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('email', sa.Text(), nullable=False),
    sa.Column('name', sa.Text(), nullable=True),
    sa.Column('picture', sa.Text(), nullable=True),
    sa.Column('timezone', sa.Text(), nullable=True),
    sa.Column('role', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('last_active_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('signup_method', sa.Text(), nullable=True),
    sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_login_method', sa.Text(), nullable=True),
    sa.Column('quiet_hours_enabled', sa.Boolean(), nullable=True),
    sa.Column('quiet_hours_start_hour', sa.Integer(), nullable=True),
    sa.Column('quiet_hours_end_hour', sa.Integer(), nullable=True),
    sa.Column('hil_mode', sa.Text(), nullable=True, comment='The approval mode the user chose; NULL applies the default at read time'),
    sa.Column('hil_never_auto_tools', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False, comment='Tools auto mode never judges: they always get an approval card'),
    sa.Column('notification_channel_prefs', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='Per-channel notification opt-ins, read and written whole'),
    sa.Column('chat_channel_priority', postgresql.ARRAY(sa.Text()), nullable=True),
    sa.Column('starred_voice_ids', postgresql.ARRAY(sa.Text()), nullable=True),
    sa.Column('selected_voice_id', sa.Text(), nullable=True, comment='An id the voice provider issues; not a row of ours'),
    sa.Column('email_memory_processed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('email_memory_count', sa.Integer(), nullable=True),
    sa.Column('gmail_scanned_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('memory_backfilled', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_inactive_email_sent', sa.DateTime(timezone=True), nullable=True),
    sa.Column('inactive_email_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('last_limit_email_sent', sa.DateTime(timezone=True), nullable=True),
    sa.Column('highest_activity_tier', sa.Text(), nullable=True),
    sa.Column('highest_activity_tier_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('first_steps_collapsed', sa.Boolean(), nullable=True),
    sa.Column('first_steps_collapsed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('welcome_email_sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('marketing_contact_added_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('feature_flags', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='FeatureFlag name to on/off, read and written whole'),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('users_id_object_id_check')),
    sa.CheckConstraint("highest_activity_tier IN ('bronze', 'diamond', 'gold', 'silver')", name=op.f('users_highest_activity_tier_check')),
    sa.CheckConstraint("signup_method IN ('AppleOAuth', 'GitHubOAuth', 'GoogleOAuth', 'Impersonation', 'MagicAuth', 'MicrosoftOAuth', 'Passkey', 'Password', 'SSO')", name=op.f('users_signup_method_check')),
    sa.CheckConstraint("last_login_method IN ('AppleOAuth', 'GitHubOAuth', 'GoogleOAuth', 'Impersonation', 'MagicAuth', 'MicrosoftOAuth', 'Passkey', 'Password', 'SSO')", name=op.f('users_last_login_method_check')),
    sa.CheckConstraint("chat_channel_priority <@ ARRAY['discord', 'imessage', 'slack', 'telegram', 'whatsapp']::text[]", name=op.f('users_chat_channel_priority_check')),
    sa.CheckConstraint("hil_mode IN ('always_allow', 'always_ask', 'auto')", name=op.f('users_hil_mode_check')),
    sa.CheckConstraint("role IN ('admin', 'member')", name=op.f('users_role_check')),
    sa.CheckConstraint('(quiet_hours_enabled IS NULL) = (quiet_hours_start_hour IS NULL) AND (quiet_hours_enabled IS NULL) = (quiet_hours_end_hour IS NULL)', name=op.f('users_quiet_hours_whole_check')),
    sa.CheckConstraint('quiet_hours_start_hour BETWEEN 0 AND 23 AND quiet_hours_end_hour BETWEEN 0 AND 23', name=op.f('users_quiet_hours_hours_check')),
    sa.CheckConstraint("name <> ''", name=op.f('users_name_nonblank_check')),
    sa.CheckConstraint("picture <> ''", name=op.f('users_picture_nonblank_check')),
    sa.PrimaryKeyConstraint('id', name=op.f('users_pkey')),
    sa.CheckConstraint("email = lower(email) AND email ~ '^[^@[:space:]]+@[^@[:space:]]+$'", name=op.f('users_email_check')),
    sa.UniqueConstraint('email', name=op.f('users_email_key'))
    )
    op.create_index('ix_users_created_at', 'users', ['created_at'], unique=False)
    op.create_index('ix_users_last_active_at_created_at', 'users', ['last_active_at', 'created_at'], unique=False)
    op.create_index('ix_users_last_inactive_email_sent', 'users', ['last_inactive_email_sent'], unique=False, postgresql_where=sa.text('last_inactive_email_sent IS NOT NULL'))
    op.create_table('processed_webhooks',
    sa.Column('webhook_id', sa.Text(), nullable=False),
    sa.Column('event_type', sa.Text(), nullable=False, comment='Values the Dodo defines; the set is theirs'),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('message', sa.Text(), nullable=True),
    sa.Column('payment_id', sa.Text(), nullable=True, comment='An id the Dodo issues; not a row of ours'),
    sa.Column('subscription_id', sa.Text(), nullable=True, comment='An id the Dodo issues; not a row of ours'),
    sa.Column('processed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=True),
    sa.Column('amount_minor', sa.BigInteger(), nullable=True, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('currency', sa.Text(), nullable=True),
    sa.Column('error_code', sa.Text(), nullable=True),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f('processed_webhooks_currency_iso_4217_check')),
    sa.CheckConstraint("status IN ('abandoned', 'deferred', 'failed', 'ignored', 'processed', 'processing')", name=op.f('processed_webhooks_status_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('processed_webhooks_user_id_fkey'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('webhook_id', name=op.f('processed_webhooks_pkey'))
    )
    op.create_index('ix_processed_webhooks_processed_at', 'processed_webhooks', ['processed_at'], unique=False)
    op.create_index('ix_processed_webhooks_processed_at_claimed', 'processed_webhooks', ['processed_at'], unique=False, postgresql_where=sa.text("status = 'processing'"))
    op.create_index('ix_processed_webhooks_user_id_occurred_at', 'processed_webhooks', ['user_id', sa.literal_column('occurred_at DESC')], unique=False)
    op.create_table('outbox',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('seq', sa.BigInteger(), sa.Identity(always=True), nullable=False, comment='Write order, which rows sharing an ordering_key run in'),
    sa.Column('effect', sa.Text(), nullable=False),
    sa.Column('key', sa.Text(), nullable=False, comment='The fact the effect is owed for; one row per (effect, key), so a replay adds none'),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment="The effect's arguments, its payload model dumped as JSON"),
    sa.Column('ordering_key', sa.Text(), nullable=True, comment="Rows sharing it run one at a time in seq order; NULL when the effect's order does not matter"),
    sa.Column('user_id', sa.Text(), nullable=True, comment='The user the effect is for; NULL when it is for no account (an anonymous request)'),
    sa.Column('status', sa.Text(), server_default='pending', nullable=False),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('run_after', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False, comment="When the row may next be claimed: its first run, a retry's backoff, or a claim's lease"),
    sa.Column('last_error', sa.Text(), nullable=True, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("effect IN ('inbox_desk_provision', 'paid_person_sync', 'provider_account_revoke', 'subscription_welcome_email', 'subscription_workflow_sync', 'support_emails')", name=op.f('outbox_effect_check')),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('outbox_id_object_id_check')),
    sa.CheckConstraint("key <> ''", name=op.f('outbox_key_nonblank_check')),
    sa.CheckConstraint("ordering_key <> ''", name=op.f('outbox_ordering_key_nonblank_check')),
    sa.CheckConstraint("status IN ('done', 'failed', 'pending')", name=op.f('outbox_status_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('outbox_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('outbox_pkey')),
    sa.UniqueConstraint('effect', 'key', name=op.f('outbox_effect_key_key'))
    )
    op.create_index('ix_outbox_ordering_key_seq_pending', 'outbox', ['ordering_key', 'seq'], unique=False, postgresql_where=sa.text("status = 'pending'"))
    op.create_index('ix_outbox_run_after_pending', 'outbox', ['run_after'], unique=False, postgresql_where=sa.text("status = 'pending'"))
    op.create_index('ix_outbox_updated_at_done', 'outbox', ['updated_at'], unique=False, postgresql_where=sa.text("status = 'done'"))
    op.create_index('ix_outbox_user_id', 'outbox', ['user_id'], unique=False)
    op.create_table('auth_credentials',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('password_hash', sa.Text(), nullable=False),
    sa.Column('slot', sa.Text(), nullable=True),
    sa.Column('token_version', sa.Integer(), server_default='0', nullable=False),
    sa.Column('disabled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('auth_credentials_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', name=op.f('auth_credentials_pkey'))
    )
    op.create_index('ix_auth_credentials_slot', 'auth_credentials', ['slot'], unique=True, postgresql_where=sa.text('slot IS NOT NULL'))
    op.create_table('auth_invites',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('token_hash', sa.Text(), nullable=False),
    sa.Column('created_by', sa.Text(), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('auth_invites_id_object_id_check')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('auth_invites_created_by_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('auth_invites_pkey')),
    sa.UniqueConstraint('token_hash', name=op.f('auth_invites_token_hash_key'))
    )
    op.create_index('ix_auth_invites_created_by', 'auth_invites', ['created_by'], unique=False)
    op.create_table('briefing_state',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('schedule', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False, comment='Daily and weekly brief settings, replaced whole; {} reads as the defaults'),
    sa.Column('editions', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False, comment='Edition family to on/off/favourite, replaced whole by the settings page'),
    sa.Column('wind_down_idle_days', sa.Integer(), nullable=True),
    sa.Column('wind_down_date', sa.Date(), nullable=True),
    sa.Column('wind_down_wound_down_since', sa.DateTime(timezone=True), nullable=True),
    sa.Column('wind_down_goal_asked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('day_zero_hello', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="When and on which platform GAIA's first text after a link went out, set whole once"),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('wind_down_idle_days >= 0', name=op.f('briefing_state_wind_down_idle_days_not_negative_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('briefing_state_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', name=op.f('briefing_state_pkey'))
    )
    op.create_table('briefings',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('date', sa.Date(), nullable=False),
    sa.Column('kind', sa.Text(), server_default='daily', nullable=False),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='The composed brief (sections, calendar, blocks, pool), written and read whole'),
    sa.Column('form', sa.Text(), sa.Computed("payload ->> 'form'", persisted=True), nullable=False),
    sa.Column('stamp_city', sa.Text(), sa.Computed("payload ->> 'stamp_city'", persisted=True), nullable=True),
    sa.Column('delivered_channels', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False),
    sa.Column('link', sa.Text(), nullable=True),
    sa.Column('edition', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="The rendered edition's layout and image key, written and read whole"),
    sa.Column('edition_key', sa.Text(), sa.Computed("edition ->> 'key'", persisted=True), nullable=True),
    sa.Column('delivery_push', sa.Boolean(), nullable=True),
    sa.Column('delivery_channels', postgresql.ARRAY(sa.Text()), nullable=True),
    sa.Column('delivery_notification_kind', sa.Text(), nullable=True),
    sa.Column('delivery_held_ids', postgresql.ARRAY(sa.Text()), nullable=True),
    sa.Column('delivery_draws', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='The shuffle-bag draws this brief made and the bag states they leave, read whole'),
    sa.Column('delivery_shown', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='The sightings this brief shows, written whole into signal memory on delivery'),
    sa.Column('delivery_settlement_asked_goal', sa.Boolean(), nullable=True),
    sa.Column('delivery_settlement_winds_down', sa.Boolean(), nullable=True),
    sa.Column('delivery_done', postgresql.ARRAY(sa.Text()), nullable=True),
    sa.Column('delivery_completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('opened_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("delivered_channels <@ ARRAY['conversation', 'discord', 'email', 'imessage', 'inapp', 'push', 'slack', 'telegram', 'whatsapp']::text[]", name=op.f('briefings_delivered_channels_check')),
    sa.CheckConstraint("delivery_channels <@ ARRAY['chat', 'email']::text[]", name=op.f('briefings_delivery_channels_check')),
    sa.CheckConstraint("delivery_done <@ ARRAY['chat', 'conversation', 'notification']::text[]", name=op.f('briefings_delivery_done_check')),
    sa.CheckConstraint("delivery_notification_kind IN ('briefing_daily', 'briefing_note', 'briefing_weekly')", name=op.f('briefings_delivery_notification_kind_check')),
    sa.CheckConstraint("form IN ('edition', 'quiet_note')", name=op.f('briefings_form_check')),
    sa.CheckConstraint("kind IN ('daily', 'weekly')", name=op.f('briefings_kind_check')),
    sa.CheckConstraint('(delivery_push IS NULL) = (delivery_notification_kind IS NULL) AND (delivery_push IS NULL) = (delivery_channels IS NULL) AND (delivery_push IS NULL) = (delivery_held_ids IS NULL) AND (delivery_push IS NULL) = (delivery_draws IS NULL) AND (delivery_push IS NULL) = (delivery_shown IS NULL) AND (delivery_push IS NULL) = (delivery_settlement_asked_goal IS NULL) AND (delivery_push IS NULL) = (delivery_settlement_winds_down IS NULL) AND (delivery_push IS NULL) = (delivery_done IS NULL) AND (delivery_completed_at IS NULL OR delivery_push IS NOT NULL)', name=op.f('briefings_delivery_whole_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('briefings_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('briefings_pkey')),
    sa.UniqueConstraint('id', 'user_id', name=op.f('briefings_id_user_id_key')),
    sa.UniqueConstraint('user_id', 'date', 'kind', name=op.f('briefings_user_id_date_kind_key'))
    )
    op.create_index('ix_briefings_created_at', 'briefings', ['created_at'], unique=False)
    op.create_index('ix_briefings_edition_key', 'briefings', ['edition_key'], unique=True)
    op.create_table('browser_profiles',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('domain', sa.Text(), nullable=False),
    sa.Column('storage_state_blob', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('source', sa.Text(), nullable=True),
    sa.Column('source_browser', sa.Text(), nullable=True),
    sa.Column('source_ip', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('browser_profiles_id_object_id_check')),
    sa.CheckConstraint("source IN ('import')", name=op.f('browser_profiles_source_check')),
    sa.CheckConstraint('source IS NOT NULL OR (source_browser IS NULL AND source_ip IS NULL)', name=op.f('browser_profiles_provenance_only_when_imported_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('browser_profiles_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('browser_profiles_pkey')),
    sa.UniqueConstraint('user_id', 'domain', name=op.f('browser_profiles_user_id_domain_key'))
    )
    op.create_index('ix_browser_profiles_updated_at', 'browser_profiles', ['updated_at'], unique=False)
    op.create_table('browser_tasks',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('conversation_id', sa.Text(), nullable=False),
    sa.Column('task', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('success', sa.Boolean(), nullable=False),
    sa.Column('end', sa.Text(), nullable=True),
    sa.Column('user_step_waiting', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('handoff_domain', sa.Text(), nullable=True),
    sa.Column('session_id', sa.Text(), nullable=False, comment='An id the browser host issues; not a row of ours'),
    sa.Column('steps', sa.Integer(), server_default='0', nullable=False),
    sa.Column('step_goals', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False),
    sa.Column('step_screenshots', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False),
    sa.Column('source', sa.Text(), nullable=True),
    sa.Column('replay_url', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint(""""end" IN ('capped', 'closed', 'going_in_circles', 'host_gone', 'idle', 'out_of_time', 'paused', 'run_failed', 'stopped', 'unreachable')""", name=op.f('browser_tasks_end_check')),
    sa.CheckConstraint("source IN ('background', 'desktop', 'discord', 'imessage', 'mobile', 'slack', 'telegram', 'voice', 'web', 'whatsapp', 'workflow_system')", name=op.f('browser_tasks_source_check')),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('browser_tasks_id_object_id_check')),
    sa.CheckConstraint("status IN ('awaiting_user', 'cancelled', 'completed', 'failed', 'running')", name=op.f('browser_tasks_status_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('browser_tasks_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('browser_tasks_pkey'))
    )
    op.create_index('ix_browser_tasks_user_id_conversation_id', 'browser_tasks', ['user_id', 'conversation_id'], unique=False)
    op.create_index('ix_browser_tasks_user_id_created_at', 'browser_tasks', ['user_id', 'created_at'], unique=False)
    op.create_index('ix_browser_tasks_user_id_handoff_domain_created_at', 'browser_tasks', ['user_id', 'handoff_domain', 'created_at'], unique=False)
    op.create_table('calendar',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('selected_calendars', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('calendar_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', name=op.f('calendar_pkey'))
    )
    op.create_table('checkout_sessions',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('session_id', sa.Text(), nullable=False, comment='An id the Dodo issues; not a row of ours'),
    sa.Column('product_id', sa.Text(), nullable=True, comment='An id the Dodo issues; not a row of ours'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('checkout_sessions_id_object_id_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('checkout_sessions_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('checkout_sessions_pkey')),
    sa.UniqueConstraint('session_id', name=op.f('checkout_sessions_session_id_key'))
    )
    op.create_index('ix_checkout_sessions_user_id_created_at', 'checkout_sessions', ['user_id', 'created_at'], unique=False)
    op.create_table('composio_toolkits',
    sa.Column('slug', sa.Text(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('logo', sa.Text(), nullable=True),
    sa.Column('category', sa.Text(), server_default='other', nullable=False, comment='Values the Composio defines; the set is theirs'),
    sa.Column('auth_scheme', sa.Text(), nullable=False, comment='Values the Composio defines; the set is theirs'),
    sa.Column('auth_config_id', sa.Text(), nullable=False, comment='An id the Composio issues; not a row of ours'),
    sa.Column('created_by', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('composio_toolkits_created_by_fkey'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('slug', name=op.f('composio_toolkits_pkey'))
    )
    op.create_index(op.f('ix_composio_toolkits_created_by'), 'composio_toolkits', ['created_by'], unique=False)
    op.create_table('conversations',
    sa.Column('conversation_id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), server_default='New Chat', nullable=False),
    sa.Column('source', sa.Text(), nullable=False),
    sa.Column('system_purpose', sa.Text(), nullable=True),
    sa.Column('is_unread', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('is_onboarding_demo', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('starred', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('todo_id', sa.Text(), nullable=True),
    sa.Column('workflow_id', sa.Text(), nullable=True),
    sa.Column('artifacts', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False, comment="The conversation's artifact registry (ArtifactRegistryEntry list), replaced whole"),
    sa.Column('artifacts_unseeded', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('activity_at', sa.DateTime(timezone=True), nullable=True, comment='Last conversation activity (Mongo updatedAt); unlike updated_at, not every write'),
    sa.Column('log_head', sa.Integer(), nullable=True),
    sa.Column('state', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="The log runtime's ConversationState, replaced whole under compare-and-set on log_head and comms; SQL reads it through the generated columns below"),
    sa.Column('comms', sa.Text(), sa.Computed("state ->> 'comms'", persisted=True), nullable=True),
    sa.Column('has_unsettled_waking', sa.Boolean(), sa.Computed("coalesce(jsonb_array_length(state -> 'unsettled_waking') > 0, false)", persisted=True), nullable=False),
    sa.Column('has_work', sa.Boolean(), sa.Computed("coalesce(jsonb_array_length(state -> 'work') > 0, false)", persisted=True), nullable=False),
    sa.Column('awaiting_approval', sa.Boolean(), sa.Computed("coalesce(jsonb_path_exists(state, '$.work[*].pending_approvals[0]'::jsonpath), false)", persisted=True), nullable=False),
    sa.Column('runner_epoch', sa.Integer(), server_default='0', nullable=False),
    sa.Column('runner_held_epoch', sa.Integer(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("source IN ('background', 'desktop', 'discord', 'imessage', 'mobile', 'slack', 'telegram', 'voice', 'web', 'whatsapp', 'workflow_system')", name=op.f('conversations_source_check')),
    sa.CheckConstraint("system_purpose IN ('briefing', 'email_processing', 'getting_started', 'holo_card', 'other', 'reminder_processing', 'workflow_execution')", name=op.f('conversations_system_purpose_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('conversations_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('conversation_id', name=op.f('conversations_pkey')),
    sa.UniqueConstraint('conversation_id', 'user_id', name=op.f('conversations_conversation_id_user_id_key'))
    )
    op.create_index('ix_conversations_sweep_due', 'conversations', ['conversation_id'], unique=False, postgresql_where=sa.text('has_unsettled_waking OR has_work'))
    op.create_index('ix_conversations_todo_id', 'conversations', ['todo_id'], unique=False)
    op.create_index('ix_conversations_user_id_created_at', 'conversations', ['user_id', sa.literal_column('created_at DESC')], unique=False)
    op.create_index('ix_conversations_user_id_starred_created_at', 'conversations', ['user_id', 'starred', sa.literal_column('created_at DESC')], unique=False)
    op.create_index('ix_conversations_user_id_todo_id', 'conversations', ['user_id', 'todo_id'], unique=True, postgresql_where=sa.text('todo_id IS NOT NULL'))
    op.create_table('device_tokens',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('token', sa.Text(), nullable=False),
    sa.Column('platform', sa.Text(), nullable=False),
    sa.Column('device_id', sa.Text(), nullable=True, comment='An id the client device issues; not a row of ours'),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("platform IN ('android', 'ios')", name=op.f('device_tokens_platform_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('device_tokens_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('token', name=op.f('device_tokens_pkey'))
    )
    op.create_index('ix_device_tokens_user_id_is_active', 'device_tokens', ['user_id', 'is_active'], unique=False)
    op.create_table('e2b_sandboxes',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('shard_id', sa.Integer(), nullable=False, comment='An id the E2B issues; not a row of ours'),
    sa.Column('state', sa.Text(), nullable=False),
    sa.Column('sandbox_id', sa.Text(), nullable=True, comment='An id the E2B issues; not a row of ours'),
    sa.Column('template_id', sa.Text(), nullable=True, comment='An id the E2B issues; not a row of ours'),
    sa.Column('workspace_version', sa.Integer(), server_default='0', nullable=False),
    sa.Column('total_invocations', sa.Integer(), server_default='0', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('paused_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_canary_ts', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("state IN ('active', 'dead', 'paused')", name=op.f('e2b_sandboxes_state_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('e2b_sandboxes_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', name=op.f('e2b_sandboxes_pkey')),
    sa.UniqueConstraint('sandbox_id', name=op.f('e2b_sandboxes_sandbox_id_key'))
    )
    op.create_index('ix_e2b_sandboxes_last_used_at', 'e2b_sandboxes', ['last_used_at'], unique=False)
    op.create_index('ix_e2b_sandboxes_template_id_state', 'e2b_sandboxes', ['template_id', 'state'], unique=False)
    op.create_table('email_verdicts',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('message_id', sa.Text(), nullable=False),
    sa.Column('answers', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment="Judgment name to the classifier's probability, written and read whole"),
    sa.Column('bucket', sa.Text(), nullable=True),
    sa.Column('urgency', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='How likely the email is worth waking the user for, and the urgent choice; whole'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("bucket IN ('act', 'fyi', 'junk', 'reply')", name=op.f('email_verdicts_bucket_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('email_verdicts_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'message_id', name=op.f('email_verdicts_pkey'))
    )
    op.create_index('ix_email_verdicts_created_at', 'email_verdicts', ['created_at'], unique=False)
    op.create_table('integrations',
    sa.Column('integration_id', sa.Text(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('category', sa.Text(), nullable=False, comment="A label the integration's creator writes; no fixed set"),
    sa.Column('managed_by', sa.Text(), nullable=False),
    sa.Column('source', sa.Text(), server_default='custom', nullable=False),
    sa.Column('is_public', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('created_by', sa.Text(), nullable=True),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('slug', sa.Text(), nullable=True),
    sa.Column('mcp_server_url', sa.Text(), nullable=True),
    sa.Column('mcp_server_url_normalized', sa.Text(), nullable=True),
    sa.Column('mcp_requires_auth', sa.Boolean(), nullable=True),
    sa.Column('mcp_auth_type', sa.Text(), nullable=True),
    sa.Column('mcp_transport', sa.Text(), nullable=True),
    sa.Column('mcp_client_id', sa.Text(), nullable=True, comment='An id the MCP server issues; not a row of ours'),
    sa.Column('mcp_client_secret', sa.Text(), nullable=True),
    sa.Column('mcp_client_id_env', sa.Text(), nullable=True),
    sa.Column('mcp_client_secret_env', sa.Text(), nullable=True),
    sa.Column('mcp_oauth_scopes', postgresql.ARRAY(sa.Text()), nullable=True),
    sa.Column('mcp_oauth_metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="The MCP server's OAuth metadata endpoints by name, read and written whole"),
    sa.Column('composio_auth_config_id', sa.Text(), nullable=True, comment='An id the Composio issues; not a row of ours'),
    sa.Column('composio_toolkit', sa.Text(), nullable=True),
    sa.Column('icon_url', sa.Text(), nullable=True),
    sa.Column('display_priority', sa.Integer(), server_default='0', nullable=False),
    sa.Column('is_featured', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('content', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='LLM-written marketplace copy (use cases, how it works, FAQs), written whole at publish'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("managed_by IN ('composio', 'internal', 'mcp')", name=op.f('integrations_managed_by_check')),
    sa.CheckConstraint("mcp_auth_type IN ('bearer', 'none', 'oauth')", name=op.f('integrations_mcp_auth_type_check')),
    sa.CheckConstraint("source IN ('custom', 'platform')", name=op.f('integrations_source_check')),
    sa.CheckConstraint('(composio_auth_config_id IS NULL) = (composio_toolkit IS NULL)', name=op.f('integrations_composio_config_whole_check')),
    sa.CheckConstraint('(mcp_server_url IS NULL) = (mcp_requires_auth IS NULL) AND (mcp_server_url IS NOT NULL OR num_nonnulls(mcp_server_url_normalized, mcp_auth_type, mcp_transport, mcp_client_id, mcp_client_secret, mcp_client_id_env, mcp_client_secret_env, mcp_oauth_scopes, mcp_oauth_metadata) = 0)', name=op.f('integrations_mcp_config_whole_check')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('integrations_created_by_fkey'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('integration_id', name=op.f('integrations_pkey'))
    )
    op.create_index('ix_integrations_category', 'integrations', ['category'], unique=False)
    op.create_index('ix_integrations_created_by', 'integrations', ['created_by'], unique=False, postgresql_where=sa.text('created_by IS NOT NULL'))
    op.create_index('ix_integrations_created_by_mcp_server_url_normalized', 'integrations', ['created_by', 'mcp_server_url_normalized'], unique=True, postgresql_where=sa.text("source = 'custom' AND mcp_server_url_normalized IS NOT NULL"))
    op.create_index('ix_integrations_slug', 'integrations', ['slug'], unique=True, postgresql_where=sa.text('slug IS NOT NULL AND is_public'))
    op.create_index('ix_integrations_source_is_public_created_at', 'integrations', ['source', 'is_public', 'created_at'], unique=False)
    op.create_table('tool_output_shapes',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('tool_name', sa.Text(), nullable=False),
    sa.Column('integration_id', sa.Text(), nullable=True),
    sa.Column('output_schema', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment="The tool's observed output as a JSON-schema-like shape, replaced whole per call"),
    sa.Column('call_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('last_seen', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('tool_output_shapes_id_object_id_check')),
    sa.ForeignKeyConstraint(['integration_id'], ['integrations.integration_id'], name=op.f('tool_output_shapes_integration_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('tool_output_shapes_pkey')),
    sa.UniqueConstraint('integration_id', 'tool_name', name=op.f('tool_output_shapes_integration_id_tool_name_key'), postgresql_nulls_not_distinct=True)
    )
    op.create_table('integration_tools',
    sa.Column('integration_id', sa.Text(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['integration_id'], ['integrations.integration_id'], name=op.f('integration_tools_integration_id_fkey'), ondelete='CASCADE', initially='DEFERRED', deferrable=True),
    sa.PrimaryKeyConstraint('integration_id', 'position', name=op.f('integration_tools_pkey')),
    sa.UniqueConstraint('integration_id', 'name', name=op.f('integration_tools_integration_id_name_key')),
    )
    op.create_table('notes',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('content', sa.Text(), nullable=False),
    sa.Column('plaintext', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('notes_id_object_id_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('notes_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('notes_pkey'))
    )
    op.create_index('ix_notes_user_id_created_at', 'notes', ['user_id', sa.literal_column('created_at DESC')], unique=False)
    op.create_table('pending_platform_registrations',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('platform', sa.Text(), nullable=False),
    sa.Column('platform_user_id', sa.Text(), nullable=False, comment='An id the chat platform issues; not a row of ours'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("platform IN ('discord', 'imessage', 'slack', 'telegram', 'whatsapp')", name=op.f('pending_platform_registrations_platform_check')),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('pending_platform_registrations_id_object_id_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('pending_platform_registrations_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pending_platform_registrations_pkey')),
    sa.UniqueConstraint('platform', 'platform_user_id', name=op.f('pending_platform_registrations_platform_platform_user_id_key'))
    )
    op.create_index('ix_pending_platform_registrations_created_at', 'pending_platform_registrations', ['created_at'], unique=False)
    op.create_index('ix_pending_platform_registrations_user_id_platform', 'pending_platform_registrations', ['user_id', 'platform'], unique=False)
    op.create_table('projects',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('color', sa.Text(), nullable=True),
    sa.Column('is_default', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('projects_id_object_id_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('projects_user_id_fkey'), ondelete='CASCADE'),
    sa.CheckConstraint("description <> ''", name=op.f('projects_description_nonblank_check')),
    sa.PrimaryKeyConstraint('id', name=op.f('projects_pkey')),
    sa.UniqueConstraint('id', 'user_id', name=op.f('projects_id_user_id_key')),
    )
    op.create_index('ix_projects_user_id_created_at', 'projects', ['user_id', sa.literal_column('created_at DESC')], unique=False)
    op.create_index('uq_projects_user_id_inbox', 'projects', ['user_id'], unique=True, postgresql_where=sa.text('is_default'))
    op.create_index('ix_projects_user_id_name', 'projects', ['user_id', 'name'], unique=False)
    op.create_table('scout_recipes',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('integration_id', sa.Text(), nullable=False),
    sa.Column('tool_fingerprint', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=True),
    sa.Column('watch', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='The learned ScoutWatch (playbook, sources, criteria), replaced whole on every learn'),
    sa.Column('learned_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('scout_recipes_id_object_id_check')),
    sa.ForeignKeyConstraint(['integration_id'], ['integrations.integration_id'], name=op.f('scout_recipes_integration_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('scout_recipes_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('scout_recipes_pkey')),
    sa.UniqueConstraint('integration_id', 'tool_fingerprint', 'user_id', name=op.f('scout_recipes_integration_id_tool_fingerprint_user_id_key'), postgresql_nulls_not_distinct=True)
    )
    op.create_index('ix_scout_recipes_user_id', 'scout_recipes', ['user_id'], unique=False, postgresql_where=sa.text('user_id IS NOT NULL'))
    op.create_table('signal_memory',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('integration_id', sa.Text(), nullable=True),
    sa.Column('external_id', sa.Text(), nullable=False, comment='An id the integration the row names issues; not a row of ours'),
    sa.Column('first_seen', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen', sa.DateTime(timezone=True), nullable=False),
    sa.Column('times_shown', sa.Integer(), server_default='0', nullable=False),
    sa.Column('last_shown', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_state', sa.Text(), nullable=True, comment="GAIA's own item holds an ItemState; an integration's item, the status its app shows"),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('signal_memory_id_object_id_check')),
    sa.CheckConstraint("integration_id IS NOT NULL OR last_state IN ('failed', 'gaia', 'lookback', 'note', 'you')", name=op.f('signal_memory_last_state_check')),
    sa.ForeignKeyConstraint(['integration_id'], ['integrations.integration_id'], name=op.f('signal_memory_integration_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('signal_memory_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('signal_memory_pkey')),
    sa.UniqueConstraint('user_id', 'integration_id', 'external_id', name=op.f('signal_memory_user_id_integration_id_external_id_key'), postgresql_nulls_not_distinct=True)
    )
    op.create_index('ix_signal_memory_last_seen', 'signal_memory', ['last_seen'], unique=False)
    op.create_table('skills',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=True, comment='The owning user; NULL for a row GAIA itself owns'),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('integration_id', sa.Text(), nullable=True),
    sa.Column('license', sa.Text(), nullable=True),
    sa.Column('compatibility', sa.Text(), nullable=True),
    sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False, comment='Free-form frontmatter key-values from SKILL.md, read and written whole'),
    sa.Column('allowed_tools', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False),
    sa.Column('body_content', sa.Text(), nullable=True),
    sa.Column('vfs_path', sa.Text(), nullable=False),
    sa.Column('enabled', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('source', sa.Text(), nullable=False),
    sa.Column('source_url', sa.Text(), nullable=True),
    sa.Column('files', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False),
    sa.Column('installed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("source IN ('github', 'inline', 'upload', 'url')", name=op.f('skills_source_check')),
    sa.ForeignKeyConstraint(['integration_id'], ['integrations.integration_id'], name=op.f('skills_integration_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('skills_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('skills_pkey')),
    sa.UniqueConstraint('user_id', 'name', name=op.f('skills_user_id_name_key'), postgresql_nulls_not_distinct=True)
    )
    op.create_index('ix_skills_integration_id_enabled_user_id', 'skills', ['integration_id', 'enabled', 'user_id'], unique=False)
    op.create_index('ix_skills_user_id_installed_at', 'skills', ['user_id', sa.literal_column('installed_at DESC')], unique=False)
    op.create_table('subscriptions',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('dodo_subscription_id', sa.Text(), nullable=False, comment='An id the Dodo issues; not a row of ours'),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('product_id', sa.Text(), nullable=True, comment='An id the Dodo issues; not a row of ours'),
    sa.Column('status', sa.Text(), server_default='pending', nullable=False),
    sa.Column('quantity', sa.Integer(), nullable=True),
    sa.Column('currency', sa.Text(), nullable=True),
    sa.Column('payment_frequency_interval', sa.Text(), nullable=True, comment='Values the Dodo defines; the set is theirs'),
    sa.Column('payment_frequency_count', sa.Integer(), nullable=True),
    sa.Column('subscription_period_interval', sa.Text(), nullable=True, comment='Values the Dodo defines; the set is theirs'),
    sa.Column('subscription_period_count', sa.Integer(), nullable=True),
    sa.Column('recurring_pre_tax_amount', sa.Integer(), nullable=True),
    sa.Column('cancel_at_next_billing_date', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('next_billing_date', sa.DateTime(timezone=True), nullable=True),
    sa.Column('previous_billing_date', sa.DateTime(timezone=True), nullable=True),
    sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_event_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('discount_id', sa.Text(), nullable=True, comment='An id the Dodo issues; not a row of ours'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f('subscriptions_currency_iso_4217_check')),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('subscriptions_id_object_id_check')),
    sa.CheckConstraint("status IN ('active', 'cancelled', 'expired', 'failed', 'on_hold', 'pending')", name=op.f('subscriptions_status_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('subscriptions_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('subscriptions_pkey')),
    sa.UniqueConstraint('dodo_subscription_id', name=op.f('subscriptions_dodo_subscription_id_key'))
    )
    op.create_index('ix_subscriptions_status', 'subscriptions', ['status'], unique=False)
    op.create_index('ix_subscriptions_user_id_created_at', 'subscriptions', ['user_id', 'created_at'], unique=False)
    op.create_index('ix_subscriptions_user_id_status', 'subscriptions', ['user_id', 'status'], unique=False)
    op.create_table('support_requests',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=True),
    sa.Column('ticket_id', sa.Text(), nullable=False, comment="This row's own handle; it references nothing"),
    sa.Column('user_email', sa.Text(), nullable=False),
    sa.Column('user_name', sa.Text(), nullable=True),
    sa.Column('type', sa.Text(), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), server_default='open', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('attachments', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False, comment='SupportAttachment list uploaded with the request, written once and read whole'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("user_email = lower(user_email) AND user_email ~ '^[^@[:space:]]+@[^@[:space:]]+$'", name=op.f('support_requests_user_email_check')),
    sa.CheckConstraint("status IN ('closed', 'in_progress', 'open', 'resolved')", name=op.f('support_requests_status_check')),
    sa.CheckConstraint("type IN ('feature', 'support')", name=op.f('support_requests_type_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('support_requests_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('support_requests_pkey')),
    sa.UniqueConstraint('ticket_id', name=op.f('support_requests_ticket_id_key'))
    )
    op.create_index('ix_support_requests_user_id_created_at', 'support_requests', ['user_id', 'created_at'], unique=False)
    op.create_table('usage_snapshots',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('plan_type', sa.Text(), nullable=False),
    sa.Column('features', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False, comment='FeatureUsage per feature and period; replaced whole on every hourly merge'),
    sa.Column('snapshot_date', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('usage_snapshots_id_object_id_check')),
    sa.CheckConstraint("plan_type IN ('free', 'pro')", name=op.f('usage_snapshots_plan_type_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('usage_snapshots_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('usage_snapshots_pkey'))
    )
    op.create_index('ix_usage_snapshots_created_at', 'usage_snapshots', ['created_at'], unique=False)
    op.create_index('ix_usage_snapshots_user_id_created_at', 'usage_snapshots', ['user_id', 'created_at'], unique=False)
    op.create_index('ix_usage_snapshots_user_id_snapshot_date', 'usage_snapshots', ['user_id', 'snapshot_date'], unique=False)
    op.create_table('user_instructions',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('integration_id', sa.Text(), nullable=True),
    sa.Column('content', sa.Text(), server_default='', nullable=False),
    sa.Column('revision', sa.Integer(), server_default='0', nullable=False),
    sa.Column('updated_by', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('user_instructions_id_object_id_check')),
    sa.CheckConstraint("updated_by IN ('agent', 'user')", name=op.f('user_instructions_updated_by_check')),
    sa.ForeignKeyConstraint(['integration_id'], ['integrations.integration_id'], name=op.f('user_instructions_integration_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('user_instructions_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('user_instructions_pkey')),
    sa.UniqueConstraint('user_id', 'integration_id', name=op.f('user_instructions_user_id_integration_id_key'), postgresql_nulls_not_distinct=True)
    )
    op.create_index('ix_user_instructions_integration_id', 'user_instructions', ['integration_id'], unique=False)
    op.create_table('user_integrations',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('integration_id', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), server_default='created', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('connected_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('expired_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('expired_reason', sa.Text(), nullable=True, comment='Values the Composio defines; the set is theirs'),
    sa.Column('tools_setup', sa.Text(), nullable=True),
    sa.Column('primary_account_id', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('connected', 'created', 'expired')", name=op.f('user_integrations_status_check')),
    sa.CheckConstraint("tools_setup IN ('failed', 'ready', 'running')", name=op.f('user_integrations_tools_setup_check')),
    sa.ForeignKeyConstraint(['integration_id'], ['integrations.integration_id'], name=op.f('user_integrations_integration_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('user_integrations_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'integration_id', name=op.f('user_integrations_pkey'))
    )
    op.create_index('ix_user_integrations_integration_id_user_id', 'user_integrations', ['integration_id', 'user_id'], unique=False)
    op.create_index('ix_user_integrations_user_id_created_at', 'user_integrations', ['user_id', 'created_at'], unique=False)
    op.create_index('ix_user_integrations_user_id_status_created_at', 'user_integrations', ['user_id', 'status', 'created_at'], unique=False)
    op.create_table('user_platform_links',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('platform', sa.Text(), nullable=False),
    sa.Column('platform_user_id', sa.Text(), nullable=False, comment='An id the chat platform issues; not a row of ours'),
    sa.Column('username', sa.Text(), nullable=True),
    sa.Column('display_name', sa.Text(), nullable=True),
    sa.Column('connected_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("platform IN ('discord', 'imessage', 'slack', 'telegram', 'whatsapp')", name=op.f('user_platform_links_platform_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('user_platform_links_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'platform', name=op.f('user_platform_links_pkey')),
    sa.UniqueConstraint('platform', 'platform_user_id', name=op.f('user_platform_links_platform_platform_user_id_key'))
    )
    op.create_table('workflows',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=True, comment='The owning user; NULL for a row GAIA itself owns'),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.Column('prompt', sa.Text(), server_default='', nullable=False),
    sa.Column('icon', sa.Text(), nullable=True),
    sa.Column('icon_color', sa.Text(), nullable=True),
    sa.Column('status', sa.Text(), server_default='scheduled', nullable=False),
    sa.Column('occurrence_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('max_occurrences', sa.Integer(), nullable=True),
    sa.Column('stop_after', sa.DateTime(timezone=True), nullable=True),
    sa.Column('trigger_type', sa.Text(), nullable=False),
    sa.Column('trigger_name', sa.Text(), nullable=True),
    sa.Column('trigger_data', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="The integration trigger's provider config, a union keyed by trigger_name, read whole"),
    sa.Column('trigger_composio_trigger_ids', postgresql.ARRAY(sa.Text()), nullable=True),
    sa.Column('trigger_cron_expression', sa.Text(), nullable=True),
    sa.Column('trigger_timezone', sa.Text(), nullable=True),
    sa.Column('trigger_next_run', sa.DateTime(timezone=True), nullable=True),
    sa.Column('trigger_last_event_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('gate', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='The authored or system gate (a kind-discriminated union with a condition tree), written whole; its skip count and recent skips are gate_skipped_count and workflow_gate_skips'),
    sa.Column('gate_skipped_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('activated', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('deactivated_reason', sa.Text(), nullable=True),
    sa.Column('deactivated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('delivery', sa.Text(), nullable=False),
    sa.Column('is_public', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('is_explore', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('slug', sa.Text(), nullable=True),
    sa.Column('created_by', sa.Text(), nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('is_todo_workflow', sa.Boolean(), sa.Computed('source_todo_id IS NOT NULL', persisted=True), nullable=False),
    sa.Column('source_todo_id', sa.Text(), nullable=True),
    sa.Column('created_via', sa.Text(), nullable=True, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('source_conversation_id', sa.Text(), nullable=True),
    sa.Column('source_integration', sa.Text(), nullable=True),
    sa.Column('system_workflow_key', sa.Text(), nullable=True),
    sa.Column('integration_ids', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False),
    sa.Column('blocked_on_integrations', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False),
    sa.Column('last_playbook_discard', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='The last playbook the worker dropped and why, set and cleared whole'),
    sa.Column('use_case_categories', postgresql.ARRAY(sa.Text()), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("deactivated_reason IN ('integration_expired', 'integration_never_connected', 'invalid_schedule', 'member_removed', 'owner_not_found', 'subscription_lapsed', 'trigger_retired', 'user_dormant')", name=op.f('workflows_deactivated_reason_check')),
    sa.CheckConstraint("delivery IN ('brief', 'now', 'silent')", name=op.f('workflows_delivery_check')),
    sa.CheckConstraint("created_via IN ('chat_agent', 'system', 'todo_converted', 'todo_requested', 'user_created')", name=op.f('workflows_created_via_check')),
    sa.CheckConstraint('NOT activated OR deactivated_at IS NULL', name=op.f('workflows_deactivated_at_only_while_off_check')),
    sa.CheckConstraint('gate_skipped_count >= 0', name=op.f('workflows_gate_skipped_count_not_negative_check')),
    sa.CheckConstraint('NOT (is_explore AND activated)', name=op.f('workflows_explore_never_activated_check')),
    sa.CheckConstraint('user_id IS NOT NULL OR is_explore', name=op.f('workflows_owner_unless_explore_check')),
    sa.CheckConstraint("status IN ('cancelled', 'completed', 'executing', 'failed', 'paused', 'scheduled')", name=op.f('workflows_status_check')),
    sa.CheckConstraint("trigger_type IN ('integration', 'manual', 'schedule', 'scheduled_todo', 'todo_trigger')", name=op.f('workflows_trigger_type_check')),
    sa.CheckConstraint("trigger_name IN ('asana_task_trigger', 'calendar_event_created', 'calendar_event_starting_soon', 'github_commit_event', 'github_issue_added', 'github_pr_event', 'github_star_added', 'gmail_email_sent', 'gmail_new_message', 'gmail_poll_inbox', 'google_docs_document_deleted', 'google_docs_document_updated', 'google_docs_new_document', 'google_sheets_new_row', 'google_sheets_new_sheet', 'linear_comment_added', 'linear_issue_created', 'linear_issue_updated', 'notion_all_page_events', 'notion_new_page_in_db', 'notion_page_content_updated', 'notion_page_updated', 'slack_channel_created', 'slack_new_message', 'todoist_new_task_created')", name=op.f('workflows_trigger_name_check')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('workflows_created_by_fkey'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('workflows_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('workflows_pkey')),
    sa.UniqueConstraint('id', 'user_id', name=op.f('workflows_id_user_id_key')),
    )
    op.create_index('ix_workflows_activated_trigger_type_trigger_next_run', 'workflows', ['activated', 'trigger_type', 'trigger_next_run'], unique=False)
    op.create_index('ix_workflows_created_by', 'workflows', ['created_by'], unique=False, postgresql_where=sa.text('created_by IS NOT NULL'))
    op.create_index('ix_workflows_is_public_created_at', 'workflows', ['is_public', sa.literal_column('created_at DESC')], unique=False)
    op.create_index('ix_workflows_slug', 'workflows', ['slug'], unique=True, postgresql_where=sa.text('is_public AND slug IS NOT NULL'))
    op.create_index('ix_workflows_source_todo_id', 'workflows', ['source_todo_id', 'user_id'], unique=False, postgresql_where=sa.text('source_todo_id IS NOT NULL'))
    op.create_index('ix_workflows_trigger_composio_trigger_ids', 'workflows', ['trigger_composio_trigger_ids'], unique=False, postgresql_using='gin')
    op.create_index('ix_workflows_explore', 'workflows', ['id'], unique=False, postgresql_where=sa.text('is_explore IS TRUE'))
    op.create_index('ix_workflows_user_id_activated_created_at', 'workflows', ['user_id', 'activated', sa.literal_column('created_at DESC')], unique=False)
    op.create_index('ix_workflows_user_id_activated_trigger_type', 'workflows', ['user_id', 'activated', 'trigger_type'], unique=False)
    op.create_index('ix_workflows_user_id_created_at', 'workflows', ['user_id', sa.literal_column('created_at DESC')], unique=False)
    op.create_index('ix_workflows_user_id_system_workflow_key', 'workflows', ['user_id', 'system_workflow_key'], unique=True, postgresql_nulls_not_distinct=True, postgresql_where=sa.text('system_workflow_key IS NOT NULL'))
    op.create_index('ix_workflows_user_id_updated_at', 'workflows', ['user_id', sa.literal_column('updated_at DESC')], unique=False)
    op.create_table('approval_ledger',
    sa.Column('approval_id', sa.Text(), nullable=False),
    sa.Column('conversation_id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('fingerprint', sa.Text(), nullable=False),
    sa.Column('tool_name', sa.Text(), nullable=False),
    sa.Column('tool_key', sa.Text(), nullable=True),
    sa.Column('args', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False, comment="The gated tool call's arguments as proposed, read and executed whole"),
    sa.Column('account', sa.Text(), nullable=True),
    sa.Column('summary', sa.Text(), server_default='', nullable=False),
    sa.Column('preview', sa.Text(), server_default='', nullable=False),
    sa.Column('owner_agent', sa.Text(), server_default='', nullable=False),
    sa.Column('owner_run_type', sa.Text(), nullable=True),
    sa.Column('owner_id', sa.Text(), nullable=True, comment='The id of an agent run; those are not rows'),
    sa.Column('proposing_run_id', sa.Text(), nullable=True, comment='The id of an agent run; those are not rows'),
    sa.Column('approved_draft_digest', sa.Text(), nullable=True),
    sa.Column('task_id', sa.Text(), nullable=True, comment='The id of a background work item; those are not rows'),
    sa.Column('delivering_since', sa.DateTime(timezone=True), nullable=True),
    sa.Column('outcome', sa.Text(), nullable=True),
    sa.Column('action', sa.Text(), nullable=True),
    sa.Column('feedback', sa.Text(), nullable=True),
    sa.Column('decided_by', sa.Text(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('v', sa.Integer(), server_default='0', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('executing_started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("action IN ('executed', 'executing', 'failed', 'unknown')", name=op.f('approval_ledger_action_check')),
    sa.CheckConstraint("(owner_run_type IS NULL) = (owner_id IS NULL)", name=op.f('approval_ledger_owner_whole_check')),
    sa.CheckConstraint("owner_run_type IN ('todo', 'workflow')", name=op.f('approval_ledger_owner_run_type_check')),
    sa.CheckConstraint("outcome IN ('approved', 'cancelled', 'denied', 'expired', 'withdrawn')", name=op.f('approval_ledger_outcome_check')),
    sa.ForeignKeyConstraint(['conversation_id', 'user_id'], ['conversations.conversation_id', 'conversations.user_id'], name=op.f('approval_ledger_conversation_id_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('approval_ledger_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('approval_id', name=op.f('approval_ledger_pkey')),
    sa.UniqueConstraint('approval_id', 'user_id', name=op.f('approval_ledger_approval_id_user_id_key'))
    )
    op.create_index('ix_approval_ledger_action_executing_started_at', 'approval_ledger', ['action', 'executing_started_at'], unique=False)
    op.create_index('ix_approval_ledger_conversation_id_outcome', 'approval_ledger', ['conversation_id', 'outcome'], unique=False)
    op.create_index('ix_approval_ledger_delivering_since', 'approval_ledger', ['delivering_since'], unique=False, postgresql_where=sa.text('delivering_since IS NOT NULL'))
    op.create_index('ix_approval_ledger_live_conversation_id_fingerprint', 'approval_ledger', ['conversation_id', 'fingerprint'], unique=True, postgresql_where=sa.text("outcome IS NULL OR (outcome = 'approved' AND action IS NULL)"))
    op.create_index('ix_approval_ledger_owner_run_type_owner_id_created_at', 'approval_ledger', ['owner_run_type', 'owner_id', 'created_at'], unique=False, postgresql_where=sa.text('owner_run_type IS NOT NULL'))
    op.create_index('ix_approval_ledger_pending_tool_name_created_at', 'approval_ledger', ['tool_name', 'created_at'], unique=False, postgresql_where=sa.text('outcome IS NULL'))
    op.create_index('ix_approval_ledger_user_id_outcome_created_at', 'approval_ledger', ['user_id', 'outcome', 'created_at'], unique=False)
    op.create_table('artifacts',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('conversation_id', sa.Text(), nullable=True),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('program', sa.Text(), nullable=False),
    sa.Column('brief_hash', sa.Text(), nullable=False),
    sa.Column('model', sa.Text(), nullable=False),
    sa.Column('repairs', sa.Integer(), server_default='0', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('artifacts_id_object_id_check')),
    sa.CheckConstraint("kind IN ('comparison', 'dashboard', 'document', 'memo', 'plan', 'report')", name=op.f('artifacts_kind_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('artifacts_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('artifacts_pkey')),
    sa.UniqueConstraint('id', 'user_id', name=op.f('artifacts_id_user_id_key'))
    )
    op.create_index('ix_artifacts_user_id_created_at', 'artifacts', ['user_id', 'created_at'], unique=False)
    op.create_table('bot_sessions',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('session_key', sa.Text(), nullable=False),
    sa.Column('conversation_id', sa.Text(), nullable=False),
    sa.Column('platform', sa.Text(), nullable=False),
    sa.Column('platform_user_id', sa.Text(), nullable=False, comment='An id the chat platform issues; not a row of ours'),
    sa.Column('channel_id', sa.Text(), nullable=True, comment='An id the chat platform issues; not a row of ours'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('delivered_seq', sa.Integer(), nullable=True),
    sa.Column('owed_seq', sa.Integer(), nullable=True),
    sa.Column('partial_reply_id', sa.Text(), nullable=True, comment='The id of a reply still streaming; those are not rows'),
    sa.Column('partial_reply_bubbles', sa.Integer(), nullable=True),
    sa.Column('partial_reply_open_message_ids', postgresql.ARRAY(sa.Text()), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("platform IN ('discord', 'imessage', 'slack', 'telegram', 'whatsapp')", name=op.f('bot_sessions_platform_check')),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('bot_sessions_id_object_id_check')),
    sa.CheckConstraint('(delivered_seq IS NULL) = (owed_seq IS NULL)', name=op.f('bot_sessions_delivery_whole_check')),
    sa.CheckConstraint('(partial_reply_id IS NULL) = (partial_reply_bubbles IS NULL) AND (partial_reply_id IS NULL) = (partial_reply_open_message_ids IS NULL) AND (partial_reply_id IS NULL OR delivered_seq IS NOT NULL)', name=op.f('bot_sessions_partial_reply_whole_check')),
    sa.PrimaryKeyConstraint('id', name=op.f('bot_sessions_pkey')),
    sa.UniqueConstraint('session_key', name=op.f('bot_sessions_session_key_key'))
    )
    op.create_index('ix_bot_sessions_conversation_id', 'bot_sessions', ['conversation_id'], unique=False)
    op.create_index('ix_bot_sessions_platform_platform_user_id', 'bot_sessions', ['platform', 'platform_user_id'], unique=False)
    op.create_index('ix_bot_sessions_updated_at', 'bot_sessions', ['updated_at'], unique=False)
    op.create_table('briefing_state_shuffle_bags',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('bag', sa.Text(), nullable=False),
    sa.Column('member_order', postgresql.ARRAY(sa.Text()), nullable=False),
    sa.Column('next_index', sa.Integer(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("bag IN ('artwork', 'edition_family', 'stamp_city')", name=op.f('briefing_state_shuffle_bags_bag_check')),
    sa.CheckConstraint('next_index >= 0', name=op.f('briefing_state_shuffle_bags_next_index_not_negative_check')),
    sa.ForeignKeyConstraint(['user_id'], ['briefing_state.user_id'], name=op.f('briefing_state_shuffle_bags_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'bag', name=op.f('briefing_state_shuffle_bags_pkey'))
    )
    op.create_table('conversation_entries',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('conversation_id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('seq', sa.Integer(), nullable=False),
    sa.Column('entry_id', sa.Text(), nullable=False, comment="This row's own handle; it references nothing"),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revision', sa.Integer(), nullable=True),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('text', sa.Text(), nullable=True),
    sa.Column('reply_id', sa.Text(), nullable=True, comment="This row's own handle; it references nothing"),
    sa.Column('task_id', sa.Text(), nullable=True, comment='The id of a background work item; those are not rows'),
    sa.Column('approval_id', sa.Text(), nullable=True, comment="This row's own handle; it references nothing"),
    sa.Column('pinned', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('tool_data', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="The entry's tool cards; the retention sweep rewrites them apart from the body"),
    sa.Column('outputs_dropped', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('body', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False, comment="The entry's remaining message fields, shaped by its kind, read and written whole"),
    sa.Column('surface', sa.Text(), sa.Computed("body ->> 'surface'", persisted=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('conversation_entries_id_object_id_check')),
    sa.CheckConstraint("kind IN ('approval_decided', 'approval_requested', 'barge_in', 'notice', 'reply', 'reply_settled', 'stop_requested', 'todo_woke', 'user_message', 'wait_met', 'work_finished', 'work_started', 'workflow_fired')", name=op.f('conversation_entries_kind_check')),
    sa.ForeignKeyConstraint(['conversation_id', 'user_id'], ['conversations.conversation_id', 'conversations.user_id'], name=op.f('conversation_entries_conversation_id_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('conversation_entries_user_id_fkey'), ondelete='CASCADE'),
    sa.CheckConstraint("text <> ''", name=op.f('conversation_entries_text_nonblank_check')),
    sa.PrimaryKeyConstraint('id', name=op.f('conversation_entries_pkey')),
    sa.UniqueConstraint('conversation_id', 'entry_id', name=op.f('conversation_entries_conversation_id_entry_id_key')),
    sa.UniqueConstraint('conversation_id', 'user_id', 'seq', name=op.f('conversation_entries_conversation_id_user_id_seq_key'))
    )
    op.create_index('ix_conversation_entries_at_outputs_to_drop', 'conversation_entries', ['at'], unique=False, postgresql_where=sa.text('NOT outputs_dropped AND jsonb_array_length(tool_data) > 0'))
    op.create_index('ix_conversation_entries_user_id_at_pinned', 'conversation_entries', ['user_id', 'at'], unique=False, postgresql_where=sa.text('pinned'))
    op.create_index('ix_conversation_entries_user_id_entry_id', 'conversation_entries', ['user_id', 'entry_id'], unique=False)
    op.create_index('ix_conversation_entries_user_id_kind_at', 'conversation_entries', ['user_id', 'kind', 'at'], unique=False)
    op.create_index('ix_conversation_entries_user_id_reply_id', 'conversation_entries', ['user_id', 'reply_id'], unique=False, postgresql_where=sa.text('reply_id IS NOT NULL'))
    op.create_table('files',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('file_id', sa.Text(), nullable=False),
    sa.Column('filename', sa.Text(), nullable=False),
    sa.Column('type', sa.Text(), nullable=False),
    sa.Column('size', sa.BigInteger(), nullable=False),
    sa.Column('url', sa.Text(), nullable=False),
    sa.Column('public_id', sa.Text(), nullable=True, comment="This row's own handle; it references nothing"),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('page_wise_summary', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="The document's per-page summary as the summariser returned it, read and written whole"),
    sa.Column('sandbox_path', sa.Text(), nullable=True),
    sa.Column('conversation_id', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('files_user_id_fkey'), ondelete='CASCADE'),
    sa.CheckConstraint("description <> ''", name=op.f('files_description_nonblank_check')),
    sa.CheckConstraint("type ~ '^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*$'", name=op.f('files_type_media_type_check')),
    sa.PrimaryKeyConstraint('file_id', name=op.f('files_pkey')),
    sa.UniqueConstraint('public_id', name=op.f('files_public_id_key')),
    sa.UniqueConstraint('file_id', 'user_id', name=op.f('files_file_id_user_id_key'))
    )
    op.create_index('ix_files_conversation_id', 'files', ['conversation_id'], unique=False)
    op.create_index('ix_files_user_id_conversation_id', 'files', ['user_id', 'conversation_id'], unique=False)
    op.create_table('notifications',
    sa.Column('notification_id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), server_default='pending', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('read_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('request_source', sa.Text(), nullable=False),
    sa.Column('request_type', sa.Text(), server_default='info', nullable=False),
    sa.Column('request_priority', sa.Integer(), server_default='3', nullable=False),
    sa.Column('request_channels', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False, comment='The ChannelConfig list the producer asked for, read whole when routing'),
    sa.Column('request_content', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='NotificationContent (title, body, actions, rich content), rewritten whole when an action runs'),
    sa.Column('request_details', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='The kind-discriminated NotificationDetails card payload, written once and read whole'),
    sa.Column('request_message_class', sa.Text(), server_default='routine', nullable=False),
    sa.Column('request_conversation_id', sa.Text(), nullable=True),
    sa.Column('request_message', sa.Text(), nullable=True),
    sa.Column('request_todo_id', sa.Text(), nullable=True),
    sa.Column('request_workflow_id', sa.Text(), nullable=True),
    sa.Column('request_reminder_id', sa.Text(), nullable=True),
    sa.Column('request_approval_id', sa.Text(), nullable=True),
    sa.Column('request_details_conversation_id', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("request_message_class IN ('expiring', 'routine', 'urgent', 'user_timed', 'user_triggered')", name=op.f('notifications_request_message_class_check')),
    sa.CheckConstraint("request_source IN ('ai_agent', 'ai_calendar_event', 'ai_email_draft', 'ai_reminder', 'ai_todo_added', 'ai_todo_suggestion', 'approval', 'background_job', 'email_trigger', 'integration_expired', 'system_workflows_provisioned', 'todo_trigger', 'usage_limit', 'workflow_completed', 'workflow_failed')", name=op.f('notifications_request_source_check')),
    sa.CheckConstraint("request_type IN ('error', 'info', 'success', 'warning')", name=op.f('notifications_request_type_check')),
    sa.CheckConstraint("status IN ('archived', 'delivered', 'failed', 'pending', 'read')", name=op.f('notifications_status_check')),
    sa.CheckConstraint('request_priority BETWEEN 1 AND 5', name=op.f('notifications_request_priority_range_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('notifications_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('notification_id', name=op.f('notifications_pkey')),
    sa.UniqueConstraint('notification_id', 'user_id', name=op.f('notifications_notification_id_user_id_key'))
    )
    op.create_index('ix_notifications_created_at', 'notifications', ['created_at'], unique=False)
    op.create_index('ix_notifications_request_conversation_id', 'notifications', ['request_conversation_id'], unique=False, postgresql_where=sa.text('request_conversation_id IS NOT NULL'))
    op.create_index('ix_notifications_user_id_created_at', 'notifications', ['user_id', 'created_at'], unique=False)
    op.create_index('ix_notifications_user_id_status_created_at', 'notifications', ['user_id', 'status', 'created_at'], unique=False)
    op.create_table('playbooks',
    sa.Column('playbook_id', sa.Text(), nullable=False),
    sa.Column('workflow_id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('steps', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='The authored steps (tool and for_each union, nested), replaced whole per revision'),
    sa.Column('result_brief', sa.Text(), nullable=False),
    sa.Column('workflow_hash', sa.Text(), nullable=False),
    sa.Column('authored_run_id', sa.Text(), nullable=True, comment='The id of an agent run; those are not rows'),
    sa.Column('last_run_status', sa.Text(), server_default='not_run', nullable=False),
    sa.Column('last_run_reason', sa.Text(), nullable=True, comment='A label the check that judged the run writes; no fixed set'),
    sa.Column('suspect_streak', sa.Integer(), server_default='0', nullable=False),
    sa.Column('heal_attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('revision', sa.Integer(), server_default='0', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("last_run_status IN ('failed', 'not_run', 'success', 'suspect')", name=op.f('playbooks_last_run_status_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('playbooks_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workflow_id', 'user_id'], ['workflows.id', 'workflows.user_id'], name=op.f('playbooks_workflow_id_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('playbook_id', name=op.f('playbooks_pkey')),
    sa.UniqueConstraint('playbook_id', 'user_id', name=op.f('playbooks_playbook_id_user_id_key')),
    sa.UniqueConstraint('workflow_id', 'user_id', name=op.f('playbooks_workflow_id_user_id_key'))
    )
    op.create_index('ix_playbooks_user_id', 'playbooks', ['user_id'], unique=False)
    op.create_table('reminders',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('repeat', sa.Text(), nullable=True),
    sa.Column('scheduled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('status', sa.Text(), server_default='scheduled', nullable=False),
    sa.Column('occurrence_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('max_occurrences', sa.Integer(), nullable=True),
    sa.Column('stop_after', sa.DateTime(timezone=True), nullable=True),
    sa.Column('source_conversation_id', sa.Text(), nullable=True),
    sa.Column('timezone', sa.Text(), nullable=True),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='What the reminder says, written and read whole; title and body surface below'),
    sa.Column('title', sa.Text(), sa.Computed("payload ->> 'title'", persisted=True), nullable=True),
    sa.Column('body', sa.Text(), sa.Computed("payload ->> 'body'", persisted=True), nullable=True),
    sa.Column('pause_reason', sa.Text(), nullable=True),
    sa.Column('paused_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('reminders_id_object_id_check')),
    sa.CheckConstraint("status = 'paused' OR paused_at IS NULL", name=op.f('reminders_paused_at_only_while_paused_check')),
    sa.CheckConstraint("pause_reason IN ('integration_expired', 'integration_never_connected', 'invalid_schedule', 'member_removed', 'owner_not_found', 'subscription_lapsed', 'trigger_retired', 'user_dormant')", name=op.f('reminders_pause_reason_check')),
    sa.CheckConstraint("status IN ('cancelled', 'completed', 'executing', 'failed', 'paused', 'scheduled')", name=op.f('reminders_status_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('reminders_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('reminders_pkey')),
    sa.UniqueConstraint('id', 'user_id', name=op.f('reminders_id_user_id_key'))
    )
    op.create_index('ix_reminders_scheduled_at', 'reminders', ['scheduled_at'], unique=False)
    op.create_index('ix_reminders_source_conversation_id', 'reminders', ['source_conversation_id'], unique=False, postgresql_where=sa.text('source_conversation_id IS NOT NULL'))
    op.create_index('ix_reminders_status_scheduled_at', 'reminders', ['status', 'scheduled_at'], unique=False)
    op.create_index('ix_reminders_user_id_status', 'reminders', ['user_id', 'status'], unique=False)
    op.create_table('scout_recipe_failures',
    sa.Column('recipe_id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['recipe_id'], ['scout_recipes.id'], name=op.f('scout_recipe_failures_recipe_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('scout_recipe_failures_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('recipe_id', 'user_id', name=op.f('scout_recipe_failures_pkey'))
    )
    op.create_index('ix_scout_recipe_failures_user_id', 'scout_recipe_failures', ['user_id'], unique=False)
    op.create_table('scouts',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('integration_id', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('tool_fingerprint', sa.Text(), nullable=False),
    sa.Column('recipe_id', sa.Text(), nullable=True),
    sa.Column('learned_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('failed_learns', sa.Integer(), server_default='0', nullable=False),
    sa.Column('next_learn_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('failed_replays', sa.Integer(), server_default='0', nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('scouts_id_object_id_check')),
    sa.CheckConstraint("status IN ('learn_failed', 'nothing_to_watch', 'watching')", name=op.f('scouts_status_check')),
    sa.ForeignKeyConstraint(['integration_id'], ['integrations.integration_id'], name=op.f('scouts_integration_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['recipe_id'], ['scout_recipes.id'], name=op.f('scouts_recipe_id_fkey'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('scouts_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('scouts_pkey')),
    sa.UniqueConstraint('user_id', 'integration_id', name=op.f('scouts_user_id_integration_id_key'))
    )
    op.create_index('ix_scouts_recipe_id', 'scouts', ['recipe_id'], unique=False, postgresql_where=sa.text('recipe_id IS NOT NULL'))
    op.create_table('todos',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('labels', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False),
    sa.Column('due_date', sa.DateTime(timezone=True), nullable=True),
    sa.Column('due_date_timezone', sa.Text(), nullable=True),
    sa.Column('priority', sa.Text(), server_default='none', nullable=False),
    sa.Column('project_id', sa.Text(), nullable=True),
    sa.Column('completed', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('workflow_id', sa.Text(), nullable=True),
    sa.Column('vfs_path', sa.Text(), nullable=True),
    sa.Column('scheduled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('recurrence', sa.Text(), nullable=True),
    sa.Column('gaia_retry_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('parent_todo_id', sa.Text(), nullable=True),
    sa.Column('delivery', sa.Text(), server_default='now', nullable=False),
    sa.Column('reads_only_from_apps', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('pause_reason', sa.Text(), nullable=True),
    sa.Column('paused_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('waiting_on', sa.Text(), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_by', sa.Text(), nullable=True),
    sa.Column('canvas_content', sa.Text(), nullable=True),
    sa.Column('activity_content', sa.Text(), nullable=True),
    sa.Column('observations_content', sa.Text(), nullable=True),
    sa.Column('log_content', sa.Text(), nullable=True),
    sa.Column('source_conversation_id', sa.Text(), nullable=True),
    sa.Column('external_ref_source', sa.Text(), nullable=True),
    sa.Column('external_ref_id', sa.Text(), nullable=True, comment='An id the integration the row names issues; not a row of ours'),
    sa.Column('external_ref_account', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('activity_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False, comment='When the user or GAIA last acted on the todo; a note repair leaves it'),
    sa.CheckConstraint("completed_by IN ('gaia', 'system', 'trigger', 'user')", name=op.f('todos_completed_by_check')),
    sa.CheckConstraint("delivery IN ('brief', 'now', 'silent')", name=op.f('todos_delivery_check')),
    sa.CheckConstraint("external_ref_id <> ''", name=op.f('todos_external_ref_id_not_empty_check')),
    sa.CheckConstraint('pause_reason IS NOT NULL OR paused_at IS NULL', name=op.f('todos_paused_at_only_while_paused_check')),
    sa.CheckConstraint('completed = (completed_at IS NOT NULL)', name=op.f('todos_completed_has_its_time_check')),
    sa.CheckConstraint("external_ref_source IN ('app_learner', 'gmail_thread', 'inbox_desk')", name=op.f('todos_external_ref_source_check')),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('todos_id_object_id_check')),
    sa.CheckConstraint("pause_reason IN ('integration_expired', 'integration_never_connected', 'invalid_schedule', 'member_removed', 'owner_not_found', 'subscription_lapsed', 'trigger_retired', 'user_dormant')", name=op.f('todos_pause_reason_check')),
    sa.CheckConstraint("priority IN ('high', 'low', 'medium', 'none')", name=op.f('todos_priority_check')),
    sa.CheckConstraint("waiting_on IN ('event', 'sub_todos', 'time', 'unplanned')", name=op.f('todos_waiting_on_check')),
    sa.CheckConstraint('(external_ref_source IS NULL) = (external_ref_id IS NULL) AND (external_ref_account IS NULL OR external_ref_id IS NOT NULL)', name=op.f('todos_external_ref_whole_check')),
    sa.ForeignKeyConstraint(['parent_todo_id', 'user_id'], ['todos.id', 'todos.user_id'], name=op.f('todos_parent_todo_id_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['project_id', 'user_id'], ['projects.id', 'projects.user_id'], name=op.f('todos_project_id_user_id_fkey'), ondelete='SET NULL (project_id)'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('todos_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workflow_id', 'user_id'], ['workflows.id', 'workflows.user_id'], name=op.f('todos_workflow_id_user_id_fkey'), ondelete='SET NULL (workflow_id)'),
    sa.CheckConstraint("description <> ''", name=op.f('todos_description_nonblank_check')),
    sa.CheckConstraint("activity_content <> ''", name=op.f('todos_activity_content_nonblank_check')),
    sa.PrimaryKeyConstraint('id', name=op.f('todos_pkey')),
    sa.UniqueConstraint('id', 'user_id', name=op.f('todos_id_user_id_key')),
    )
    op.create_index('ix_todos_labels', 'todos', ['labels'], unique=False, postgresql_using='gin')
    op.create_index('ix_todos_parent_todo_id_completed', 'todos', ['parent_todo_id', 'completed'], unique=False, postgresql_where=sa.text('parent_todo_id IS NOT NULL'))
    op.create_index('ix_todos_project_id_completed', 'todos', ['project_id', 'completed'], unique=False)
    op.create_index('ix_todos_project_id_due_date', 'todos', ['project_id', 'due_date'], unique=False)
    op.create_index('ix_todos_scheduled_at_gaia_retry_count', 'todos', ['scheduled_at', 'gaia_retry_count'], unique=False, postgresql_where=sa.text('completed = false AND pause_reason IS NULL'))
    op.create_index('ix_todos_source_conversation_id', 'todos', ['source_conversation_id'], unique=False, postgresql_where=sa.text('source_conversation_id IS NOT NULL'))
    op.create_index('ix_todos_user_id_completed_completed_at', 'todos', ['user_id', 'completed', 'completed_at'], unique=False)
    op.create_index('ix_todos_user_id_completed_created_at', 'todos', ['user_id', 'completed', sa.literal_column('created_at DESC')], unique=False)
    op.create_index('ix_todos_user_id_completed_due_date', 'todos', ['user_id', 'completed', 'due_date'], unique=False)
    op.create_index('ix_todos_user_id_created_at', 'todos', ['user_id', sa.literal_column('created_at DESC')], unique=False)
    op.create_index('ix_todos_user_id_due_date', 'todos', ['user_id', 'due_date'], unique=False)
    op.create_index('ix_todos_user_id_due_date_created_at', 'todos', ['user_id', 'due_date', sa.literal_column('created_at DESC')], unique=False, postgresql_where=sa.text('due_date IS NOT NULL'))
    op.create_index('ix_todos_user_id_external_ref_open', 'todos', ['user_id', 'external_ref_source', 'external_ref_id'], unique=True, postgresql_where=sa.text('external_ref_id IS NOT NULL AND completed = false'))
    op.create_index('ix_todos_user_id_external_ref_source_completed_at', 'todos', ['user_id', 'external_ref_source', 'completed_at'], unique=False, postgresql_where=sa.text('external_ref_source IS NOT NULL'))
    op.create_index('ix_todos_user_id_external_ref_source_created_at', 'todos', ['user_id', 'external_ref_source', 'created_at'], unique=False, postgresql_where=sa.text('external_ref_source IS NOT NULL'))
    op.create_index('ix_todos_user_id_priority_created_at', 'todos', ['user_id', 'priority', sa.literal_column('created_at DESC')], unique=False)
    op.create_index('ix_todos_workflow_id', 'todos', ['workflow_id'], unique=False, postgresql_where=sa.text('workflow_id IS NOT NULL'))
    op.create_table('pending_brief_items',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('source', sa.Text(), nullable=False),
    sa.Column('workflow_id', sa.Text(), nullable=True),
    sa.Column('todo_id', sa.Text(), nullable=True),
    sa.Column('source_title', sa.Text(), nullable=False),
    sa.Column('conversation_id', sa.Text(), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('pending_brief_items_id_object_id_check')),
    sa.CheckConstraint("source IN ('todo', 'workflow')", name=op.f('pending_brief_items_source_check')),
    sa.CheckConstraint("source = 'workflow' OR workflow_id IS NULL", name=op.f('pending_brief_items_workflow_id_only_from_a_workflow_check')),
    sa.CheckConstraint("source = 'todo' OR todo_id IS NULL", name=op.f('pending_brief_items_todo_id_only_from_a_todo_check')),
    sa.ForeignKeyConstraint(['workflow_id', 'user_id'], ['workflows.id', 'workflows.user_id'], name=op.f('pending_brief_items_workflow_id_user_id_fkey'), ondelete='SET NULL (workflow_id)'),
    sa.ForeignKeyConstraint(['todo_id', 'user_id'], ['todos.id', 'todos.user_id'], name=op.f('pending_brief_items_todo_id_user_id_fkey'), ondelete='SET NULL (todo_id)'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('pending_brief_items_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pending_brief_items_pkey'))
    )
    op.create_index('ix_pending_brief_items_created_at', 'pending_brief_items', ['created_at'], unique=False)
    op.create_index('ix_pending_brief_items_user_id_created_at', 'pending_brief_items', ['user_id', 'created_at'], unique=False)
    op.create_index('ix_pending_brief_items_todo_id_user_id', 'pending_brief_items', ['todo_id', 'user_id'], unique=False, postgresql_where=sa.text('todo_id IS NOT NULL'))
    op.create_index('ix_pending_brief_items_workflow_id_user_id', 'pending_brief_items', ['workflow_id', 'user_id'], unique=False, postgresql_where=sa.text('workflow_id IS NOT NULL'))
    op.create_table('user_integration_accounts',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('integration_id', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('connected_account_id', sa.Text(), nullable=False, comment='An id the Composio issues; not a row of ours'),
    sa.Column('identity', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False, comment='Who the account is on the provider (email, handle, workspace), read and written whole'),
    sa.Column('label', sa.Text(), nullable=False),
    sa.Column('nickname', sa.Text(), nullable=True),
    sa.Column('connected_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expired_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('expired_reason', sa.Text(), nullable=True, comment='Values the Composio defines; the set is theirs'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id', 'integration_id'], ['user_integrations.user_id', 'user_integrations.integration_id'], name=op.f('user_integration_accounts_user_id_integration_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'integration_id', 'id', name=op.f('user_integration_accounts_pkey')),
    sa.UniqueConstraint('connected_account_id', name=op.f('user_integration_accounts_connected_account_id_key')),
    sa.UniqueConstraint('id', name=op.f('user_integration_accounts_id_key')),
    sa.UniqueConstraint('user_id', 'integration_id', 'position', name=op.f('user_integration_accounts_user_id_integration_id_position_key'), deferrable=True, initially='DEFERRED')
    )
    op.create_table('user_onboarding',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('completed', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('phase', sa.Text(), nullable=True),
    sa.Column('profession', sa.Text(), nullable=True),
    sa.Column('needs', postgresql.ARRAY(sa.Text()), nullable=True),
    sa.Column('response_style', sa.Text(), nullable=True),
    sa.Column('other_need', sa.Text(), nullable=True),
    sa.Column('language', sa.Text(), nullable=True),
    sa.Column('heard_from', sa.Text(), nullable=True),
    sa.Column('clarify_answers', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False, comment="The clarifying questions' answers as asked, read whole"),
    sa.Column('first_message_conversation_id', sa.Text(), nullable=True),
    sa.Column('getting_started_conversation_id', sa.Text(), nullable=True),
    sa.Column('holo_conversation_id', sa.Text(), nullable=True),
    sa.Column('starting_jobs_fingerprint', sa.Text(), nullable=True),
    sa.Column('starting_jobs_chips', postgresql.ARRAY(sa.Text()), nullable=True),
    sa.Column('first_message', sa.Text(), nullable=True),
    sa.Column('gmail_personalization_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('bio_status', sa.Text(), nullable=True),
    sa.Column('writing_style', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="The user's writing style summary and example, read whole"),
    sa.Column('triage_summary', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='The inbox triage summary shown in onboarding, read whole'),
    sa.Column('social_profiles', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False, comment='Social profiles found for the user, read whole'),
    sa.Column('suggested_workflows', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False),
    sa.Column('house', sa.Text(), nullable=True),
    sa.Column('personality_phrase', sa.Text(), nullable=True),
    sa.Column('user_bio', sa.Text(), server_default='', nullable=False),
    sa.Column('overlay_color', sa.Text(), nullable=False),
    sa.Column('overlay_opacity', sa.Integer(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("bio_status IN ('completed', 'no_gmail', 'pending', 'processing')", name=op.f('user_onboarding_bio_status_check')),
    sa.CheckConstraint("house IN ('bluehaven', 'frostpeak', 'greenvale', 'mistgrove')", name=op.f('user_onboarding_house_check')),
    sa.CheckConstraint("heard_from IN ('ai_assistant', 'discord', 'friend', 'github', 'google', 'hacker_news', 'instagram', 'linkedin', 'newsletter', 'podcast', 'product_hunt', 'reddit', 'somewhere_else', 'tiktok', 'twitter', 'youtube')", name=op.f('user_onboarding_heard_from_check')),
    sa.CheckConstraint("needs <@ ARRAY['calendar', 'creative_deadlines', 'creative_revisions', 'engineering_notifications', 'engineering_prs', 'executive_decisions', 'executive_reports', 'finance_numbers', 'finance_reports', 'founder_competitors', 'founder_team_updates', 'grunt_work', 'inbox', 'marketing_content', 'marketing_reports', 'mornings', 'product_feedback', 'product_specs', 'reminders', 'sales_call_research', 'sales_leads', 'student_assignments', 'student_exams', 'tools']::text[]", name=op.f('user_onboarding_needs_check')),
    sa.CheckConstraint("phase IN ('completed', 'getting_started', 'initial', 'personalization_complete', 'personalization_pending')", name=op.f('user_onboarding_phase_check')),
    sa.CheckConstraint('(starting_jobs_fingerprint IS NULL) = (starting_jobs_chips IS NULL)', name=op.f('user_onboarding_starting_jobs_whole_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('user_onboarding_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', name=op.f('user_onboarding_pkey'))
    )
    op.create_index('ix_user_onboarding_personalization_pending_updated_at', 'user_onboarding', ['updated_at'], unique=False, postgresql_where=sa.text("phase = 'personalization_pending'"))
    op.create_table('workflow_executions',
    sa.Column('execution_id', sa.Text(), nullable=False),
    sa.Column('workflow_id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), server_default='running', nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('duration_seconds', sa.Numeric(), sa.Computed('extract(epoch FROM completed_at - started_at)', persisted=True), nullable=True),
    sa.Column('conversation_id', sa.Text(), nullable=True),
    sa.Column('summary', sa.Text(), nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('trigger_type', sa.Text(), server_default='manual', nullable=False),
    sa.Column('end_reason', sa.Text(), nullable=True),
    sa.Column('run_mode', sa.Text(), server_default='agent', nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('playbook_id', sa.Text(), nullable=True),
    sa.Column('playbook_reason', sa.Text(), nullable=True, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('scheduled_for', sa.DateTime(timezone=True), nullable=True),
    sa.Column('delivery', sa.Text(), nullable=True),
    sa.Column('notification_id', sa.Text(), nullable=True),
    sa.Column('trace', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False, comment="The run's tool calls in order, written once at completion and read whole"),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('failed', 'running', 'skipped', 'success')", name=op.f('workflow_executions_status_check')),
    sa.CheckConstraint("trigger_type IN ('integration', 'manual', 'schedule', 'scheduled_todo', 'todo_trigger')", name=op.f('workflow_executions_trigger_type_check')),
    sa.CheckConstraint("end_reason IN ('agent_error', 'awaiting_answer', 'cost_budget', 'interrupted', 'not_connected', 'onboarding_incomplete', 'overlapped', 'owner_dormant', 'playbook_fallback_failed', 'quota_exhausted', 'timed_out', 'unpaid')", name=op.f('workflow_executions_end_reason_check')),
    sa.CheckConstraint("run_mode IN ('agent', 'heal', 'replay', 'replay_fallback', 'system')", name=op.f('workflow_executions_run_mode_check')),
    sa.CheckConstraint("playbook_reason IN ('heal', 'heal_attempts_exhausted', 'lookup_failed', 'no_playbook', 'replay_stopped', 'replay_suspect', 'stale_workflow_hash', 'stopped_by_user', 'wait_met', 'workflow_hash_match')", name=op.f('workflow_executions_playbook_reason_check')),
    sa.CheckConstraint("delivery IN ('brief', 'now', 'silent')", name=op.f('workflow_executions_delivery_check')),
    sa.CheckConstraint("(status = 'running') = (completed_at IS NULL)", name=op.f('workflow_executions_running_until_completed_check')),
    sa.CheckConstraint("(status IN ('running', 'success')) = (end_reason IS NULL)", name=op.f('workflow_executions_end_reason_unless_running_or_success_check')),
    sa.CheckConstraint("(status = 'skipped') = (end_reason IN ('awaiting_answer', 'cost_budget', 'not_connected', 'onboarding_incomplete', 'overlapped', 'owner_dormant', 'quota_exhausted', 'unpaid'))", name=op.f('workflow_executions_skip_reason_only_when_skipped_check')),
    sa.CheckConstraint("status <> 'skipped' OR completed_at = started_at", name=op.f('workflow_executions_skipped_never_ran_check')),
    sa.ForeignKeyConstraint(['playbook_id', 'user_id'], ['playbooks.playbook_id', 'playbooks.user_id'], name=op.f('workflow_executions_playbook_id_user_id_fkey'), ondelete='SET NULL (playbook_id)'),
    sa.ForeignKeyConstraint(['notification_id', 'user_id'], ['notifications.notification_id', 'notifications.user_id'], name=op.f('workflow_executions_notification_id_user_id_fkey'), ondelete='SET NULL (notification_id)'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('workflow_executions_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workflow_id', 'user_id'], ['workflows.id', 'workflows.user_id'], name=op.f('workflow_executions_workflow_id_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('execution_id', name=op.f('workflow_executions_pkey')),
    sa.UniqueConstraint('execution_id', 'user_id', name=op.f('workflow_executions_execution_id_user_id_key'))
    )
    op.create_index('ix_workflow_executions_conversation_id', 'workflow_executions', ['conversation_id'], unique=False, postgresql_where=sa.text('conversation_id IS NOT NULL'))
    op.create_index('ix_workflow_executions_user_id_started_at', 'workflow_executions', ['user_id', sa.literal_column('started_at DESC')], unique=False)
    op.create_index('ix_workflow_executions_workflow_id_status', 'workflow_executions', ['workflow_id', 'status'], unique=False)
    op.create_index('ix_workflow_executions_with_trace', 'workflow_executions', ['workflow_id', 'user_id', sa.literal_column('started_at DESC')], unique=False, postgresql_where=sa.text(TRACED_RUN))
    op.create_index('ix_workflow_executions_workflow_id_user_id_started_at', 'workflow_executions', ['workflow_id', 'user_id', sa.literal_column('started_at DESC')], unique=False)
    op.create_table('llm_calls',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=True),
    sa.Column('agent_name', sa.Text(), nullable=False),
    sa.Column('background', sa.Boolean(), nullable=False),
    sa.Column('charge_to_budget', sa.Boolean(), nullable=False),
    sa.Column('model_requested', sa.Text(), nullable=False),
    sa.Column('model_served', sa.Text(), nullable=True),
    sa.Column('provider', sa.Text(), nullable=True, comment='Values the model provider defines; the set is theirs'),
    sa.Column('input_tokens', sa.Integer(), server_default='0', nullable=False),
    sa.Column('cached_tokens', sa.Integer(), server_default='0', nullable=False),
    sa.Column('output_tokens', sa.Integer(), server_default='0', nullable=False),
    sa.Column('reasoning_tokens', sa.Integer(), server_default='0', nullable=False),
    sa.Column('audio_seconds', sa.Numeric(), server_default='0', nullable=False),
    sa.Column('cost_usd', sa.Numeric(), server_default='0', nullable=False),
    sa.Column('cost_source', sa.Text(), nullable=False),
    sa.Column('generation_id', sa.Text(), nullable=True, comment='An id the model provider issues; not a row of ours'),
    sa.Column('finish_reason', sa.Text(), nullable=True, comment='Values the model provider defines; the set is theirs'),
    sa.Column('error_family', sa.Text(), nullable=True),
    sa.Column('conversation_id', sa.Text(), nullable=True),
    sa.Column('lane_thread', sa.Text(), nullable=True),
    sa.Column('root_request_id', sa.Text(), nullable=True, comment='The id of an HTTP request; those are not rows'),
    sa.Column('workflow_id', sa.Text(), nullable=True),
    sa.Column('workflow_execution_id', sa.Text(), nullable=True),
    sa.Column('job_id', sa.Text(), nullable=True, comment='The id of an ARQ job; those are not rows'),
    sa.Column('task_name', sa.Text(), nullable=True),
    sa.Column('cause_seq', sa.Integer(), nullable=True),
    sa.Column('channel', sa.Text(), nullable=True),
    sa.Column('duration_ms', sa.Integer(), nullable=True),
    sa.Column('backfill_key', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("cost_source IN ('provider', 'table')", name=op.f('llm_calls_cost_source_check')),
    sa.CheckConstraint("error_family IN ('invalid_request', 'no_usage', 'other', 'provider_unavailable', 'rate_limit', 'timeout')", name=op.f('llm_calls_error_family_check')),
    sa.CheckConstraint("channel IN ('background', 'desktop', 'discord', 'imessage', 'mobile', 'slack', 'system', 'telegram', 'todo', 'voice', 'web', 'whatsapp', 'workflow', 'workflow_system')", name=op.f('llm_calls_channel_check')),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('llm_calls_id_object_id_check')),
    sa.CheckConstraint('user_id IS NOT NULL OR num_nulls(conversation_id, workflow_id, workflow_execution_id) = 3', name=op.f('llm_calls_run_ids_need_owner_check')),
    sa.ForeignKeyConstraint(['conversation_id', 'user_id'], ['conversations.conversation_id', 'conversations.user_id'], name=op.f('llm_calls_conversation_id_user_id_fkey'), ondelete='SET NULL (conversation_id)'),
    sa.ForeignKeyConstraint(['workflow_id', 'user_id'], ['workflows.id', 'workflows.user_id'], name=op.f('llm_calls_workflow_id_user_id_fkey'), ondelete='SET NULL (workflow_id)'),
    sa.ForeignKeyConstraint(['workflow_execution_id', 'user_id'], ['workflow_executions.execution_id', 'workflow_executions.user_id'], name=op.f('llm_calls_workflow_execution_id_user_id_fkey'), ondelete='SET NULL (workflow_execution_id)'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('llm_calls_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('llm_calls_pkey'))
    )
    op.create_index('ix_llm_calls_backfill_key', 'llm_calls', ['backfill_key'], unique=True, postgresql_where=sa.text('backfill_key IS NOT NULL'))
    op.create_index('ix_llm_calls_charged_user_id_created_at', 'llm_calls', ['user_id', 'created_at'], unique=False, postgresql_include=['id', 'root_request_id', 'input_tokens', 'output_tokens', 'cached_tokens', 'reasoning_tokens'], postgresql_where=sa.text('charge_to_budget'))
    op.create_index('ix_llm_calls_conversation_id_user_id_cause_seq', 'llm_calls', ['conversation_id', 'user_id', 'cause_seq'], unique=False)
    op.create_index('ix_llm_calls_created_at', 'llm_calls', ['created_at'], unique=False)
    op.create_index('ix_llm_calls_user_id_created_at', 'llm_calls', ['user_id', 'created_at'], unique=False, postgresql_include=['cost_usd'])
    op.create_index('ix_llm_calls_workflow_execution_id_user_id', 'llm_calls', ['workflow_execution_id', 'user_id'], unique=False, postgresql_where=sa.text('workflow_execution_id IS NOT NULL'))
    op.create_index('ix_llm_calls_workflow_id_user_id', 'llm_calls', ['workflow_id', 'user_id'], unique=False, postgresql_where=sa.text('workflow_id IS NOT NULL'))
    op.create_table('waits',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('condition', sa.Text(), nullable=False),
    sa.Column('subject_integration_id', sa.Text(), nullable=True),
    sa.Column('subject_workflow_id', sa.Text(), nullable=True),
    sa.Column('subject_conversation_id', sa.Text(), nullable=True),
    sa.Column('subject_draft_id', sa.Text(), nullable=True, comment='The id of a workflow draft card; those are not rows'),
    sa.Column('subject_name', sa.Text(), nullable=False),
    sa.Column('waiter', sa.Text(), nullable=False),
    sa.Column('waiter_conversation_id', sa.Text(), nullable=True),
    sa.Column('waiter_todo_id', sa.Text(), nullable=True),
    sa.Column('waiter_workflow_id', sa.Text(), nullable=True),
    sa.Column('stream_id', sa.Text(), nullable=True, comment='The id of an agent run; those are not rows'),
    sa.Column('claimed_by', sa.Text(), nullable=True),
    sa.Column('claimed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('number', sa.Integer(), nullable=True),
    sa.Column('reply_to', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("condition IN ('draft_trigger_configured', 'integration_connected', 'question_answered', 'workflow_trigger_configured')", name=op.f('waits_condition_check')),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('waits_id_object_id_check')),
    sa.CheckConstraint("waiter IN ('chat', 'todo', 'workflow')", name=op.f('waits_waiter_check')),
    sa.CheckConstraint('(claimed_by IS NULL) = (claimed_at IS NULL)', name=op.f('waits_claim_whole_check')),
    sa.CheckConstraint("num_nonnulls(subject_integration_id, subject_workflow_id, subject_draft_id, subject_conversation_id) = 1 AND (condition = 'integration_connected' OR subject_integration_id IS NULL) AND (condition = 'workflow_trigger_configured' OR subject_workflow_id IS NULL) AND (condition = 'draft_trigger_configured' OR subject_draft_id IS NULL) AND (condition = 'question_answered' OR subject_conversation_id IS NULL)", name=op.f('waits_subject_shape_check')),
    sa.CheckConstraint("num_nonnulls(waiter_conversation_id, waiter_todo_id, waiter_workflow_id) = 1 AND (waiter = 'chat' OR waiter_conversation_id IS NULL) AND (waiter = 'todo' OR waiter_todo_id IS NULL) AND (waiter = 'workflow' OR waiter_workflow_id IS NULL)", name=op.f('waits_waiter_shape_check')),
    sa.ForeignKeyConstraint(['subject_conversation_id', 'user_id'], ['conversations.conversation_id', 'conversations.user_id'], name=op.f('waits_subject_conversation_id_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['subject_integration_id'], ['integrations.integration_id'], name=op.f('waits_subject_integration_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['subject_workflow_id', 'user_id'], ['workflows.id', 'workflows.user_id'], name=op.f('waits_subject_workflow_id_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('waits_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['waiter_conversation_id', 'user_id'], ['conversations.conversation_id', 'conversations.user_id'], name=op.f('waits_waiter_conversation_id_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['waiter_todo_id', 'user_id'], ['todos.id', 'todos.user_id'], name=op.f('waits_waiter_todo_id_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['waiter_workflow_id', 'user_id'], ['workflows.id', 'workflows.user_id'], name=op.f('waits_waiter_workflow_id_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('waits_pkey')),
    sa.UniqueConstraint('user_id', 'condition', 'subject_integration_id', 'subject_workflow_id', 'subject_draft_id', 'subject_conversation_id', 'waiter', 'waiter_conversation_id', 'waiter_todo_id', 'waiter_workflow_id', name='waits_key', postgresql_nulls_not_distinct=True)
    )
    op.create_index('ix_waits_created_at', 'waits', ['created_at'], unique=False)
    op.create_index('ix_waits_user_id_subject_integration_id', 'waits', ['user_id', 'subject_integration_id'], unique=False, postgresql_where=sa.text('subject_integration_id IS NOT NULL'))
    op.create_index('ix_waits_user_id_subject_workflow_id', 'waits', ['user_id', 'subject_workflow_id'], unique=False, postgresql_where=sa.text('subject_workflow_id IS NOT NULL'))
    op.create_index('ix_waits_user_id_subject_draft_id', 'waits', ['user_id', 'subject_draft_id'], unique=False, postgresql_where=sa.text('subject_draft_id IS NOT NULL'))
    op.create_index('ix_waits_user_id_subject_conversation_id', 'waits', ['user_id', 'subject_conversation_id'], unique=False, postgresql_where=sa.text('subject_conversation_id IS NOT NULL'))
    op.create_index('ix_waits_user_id_waiter_conversation_id', 'waits', ['user_id', 'waiter_conversation_id'], unique=False, postgresql_where=sa.text('waiter_conversation_id IS NOT NULL'))
    op.create_index('ix_waits_user_id_waiter_todo_id', 'waits', ['user_id', 'waiter_todo_id'], unique=False, postgresql_where=sa.text('waiter_todo_id IS NOT NULL'))
    op.create_index('ix_waits_user_id_waiter_workflow_id', 'waits', ['user_id', 'waiter_workflow_id'], unique=False, postgresql_where=sa.text('waiter_workflow_id IS NOT NULL'))
    op.create_table('short_links',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('slug', sa.Text(), nullable=False),
    sa.Column('target_type', sa.Text(), nullable=False),
    sa.Column('target_todo_id', sa.Text(), nullable=True),
    sa.Column('target_briefing_id', sa.Text(), nullable=True),
    sa.Column('target_execution_id', sa.Text(), nullable=True),
    sa.Column('target_artifact_id', sa.Text(), nullable=True),
    sa.Column('target_conversation_id', sa.Text(), nullable=True),
    sa.Column('target_path', sa.Text(), nullable=True),
    sa.Column('short_id', sa.Text(), nullable=True, comment="This row's own handle; it references nothing"),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('revoked', sa.Boolean(), sa.Computed('revoked_reason IS NOT NULL', persisted=True), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_reason', sa.Text(), nullable=True),
    sa.Column('access', sa.Text(), server_default='unlisted', nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('snapshot_filename', sa.Text(), nullable=True),
    sa.Column('snapshot_mime', sa.Text(), nullable=True),
    sa.Column('snapshot_size_bytes', sa.BigInteger(), nullable=True),
    sa.Column('snapshot_render', sa.Text(), nullable=True),
    sa.Column('snapshot_content_id', sa.Text(), nullable=True, comment="This row's own handle; it references nothing"),
    sa.Column('snapshot_digest', sa.Text(), nullable=True),
    sa.Column('snapshot_has_thumbnail', sa.Boolean(), nullable=True),
    sa.Column('snapshot_rejected', sa.Text(), nullable=True),
    sa.Column('snapshot_max_access', sa.Text(), nullable=True),
    sa.Column('snapshot_restricted_by', sa.Text(), nullable=True),
    sa.Column('snapshot_published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('suspended', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("access IN ('owner', 'public', 'unlisted')", name=op.f('short_links_access_check')),
    sa.CheckConstraint("revoked_reason IN ('account_removed', 'expired', 'owner', 'rotated', 'takedown', 'target_deleted')", name=op.f('short_links_revoked_reason_check')),
    sa.CheckConstraint("snapshot_max_access IN ('owner', 'public', 'unlisted')", name=op.f('short_links_snapshot_max_access_check')),
    sa.CheckConstraint("snapshot_rejected IN ('quota', 'too_large')", name=op.f('short_links_snapshot_rejected_check')),
    sa.CheckConstraint("snapshot_render IN ('download', 'frame_active', 'image', 'image_svg', 'media', 'pdf', 'text')", name=op.f('short_links_snapshot_render_check')),
    sa.CheckConstraint("snapshot_restricted_by IN ('credential_form', 'executable', 'repeat_takedowns')", name=op.f('short_links_snapshot_restricted_by_check')),
    sa.CheckConstraint("target_type IN ('briefing', 'openui_artifact', 'todo_deliverable', 'workflow_run', 'workspace_file')", name=op.f('short_links_target_type_check')),
    sa.CheckConstraint("(target_type = 'todo_deliverable' OR target_todo_id IS NULL) AND (target_type = 'briefing' OR target_briefing_id IS NULL) AND (target_type = 'workflow_run' OR target_execution_id IS NULL) AND (target_type = 'openui_artifact' OR target_artifact_id IS NULL) AND (target_type = 'workspace_file' OR target_conversation_id IS NULL) AND (target_type = 'workspace_file' OR target_path IS NULL) AND (target_conversation_id IS NULL OR target_path IS NOT NULL)", name=op.f('short_links_target_shape_check')),
    sa.CheckConstraint('num_nonnulls(snapshot_filename, snapshot_mime, snapshot_size_bytes, snapshot_render, snapshot_has_thumbnail, snapshot_max_access, snapshot_published_at) IN (0, 7) AND (snapshot_filename IS NOT NULL OR num_nonnulls(snapshot_content_id, snapshot_digest, snapshot_rejected, snapshot_restricted_by) = 0)', name=op.f('short_links_snapshot_whole_check')),
    sa.ForeignKeyConstraint(['target_artifact_id', 'user_id'], ['artifacts.id', 'artifacts.user_id'], name=op.f('short_links_target_artifact_id_user_id_fkey'), ondelete='SET NULL (target_artifact_id)'),
    sa.ForeignKeyConstraint(['target_briefing_id', 'user_id'], ['briefings.id', 'briefings.user_id'], name=op.f('short_links_target_briefing_id_user_id_fkey'), ondelete='SET NULL (target_briefing_id)'),
    sa.ForeignKeyConstraint(['target_conversation_id', 'user_id'], ['conversations.conversation_id', 'conversations.user_id'], name=op.f('short_links_target_conversation_id_user_id_fkey'), ondelete='SET NULL (target_conversation_id)'),
    sa.ForeignKeyConstraint(['target_execution_id', 'user_id'], ['workflow_executions.execution_id', 'workflow_executions.user_id'], name=op.f('short_links_target_execution_id_user_id_fkey'), ondelete='SET NULL (target_execution_id)'),
    sa.ForeignKeyConstraint(['target_todo_id', 'user_id'], ['todos.id', 'todos.user_id'], name=op.f('short_links_target_todo_id_user_id_fkey'), ondelete='SET NULL (target_todo_id)'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('short_links_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('slug', name=op.f('short_links_pkey'))
    )
    op.create_index('ix_short_links_user_id_short_id', 'short_links', ['user_id', 'short_id'], unique=True, postgresql_where=sa.text('NOT revoked AND short_id IS NOT NULL'))
    op.create_index('ix_short_links_snapshot_content_id', 'short_links', ['snapshot_content_id'], unique=False, postgresql_where=sa.text('snapshot_content_id IS NOT NULL'))
    op.create_index('ix_short_links_user_id', 'short_links', ['user_id'], unique=False)
    op.create_index('ix_short_links_user_id_target_artifact_id', 'short_links', ['user_id', 'target_artifact_id'], unique=True, postgresql_where=sa.text('target_artifact_id IS NOT NULL AND NOT revoked'))
    op.create_index('ix_short_links_user_id_target_artifact_id_created_at', 'short_links', ['user_id', 'target_artifact_id', 'created_at'], unique=False, postgresql_where=sa.text('target_artifact_id IS NOT NULL'))
    op.create_index('ix_short_links_user_id_target_briefing_id', 'short_links', ['user_id', 'target_briefing_id'], unique=True, postgresql_where=sa.text('target_briefing_id IS NOT NULL AND NOT revoked'))
    op.create_index('ix_short_links_user_id_target_briefing_id_created_at', 'short_links', ['user_id', 'target_briefing_id', 'created_at'], unique=False, postgresql_where=sa.text('target_briefing_id IS NOT NULL'))
    op.create_index('ix_short_links_user_id_target_conversation_id_target_path', 'short_links', ['user_id', 'target_conversation_id', 'target_path'], unique=True, postgresql_where=sa.text('NOT revoked'))
    op.create_index('ix_short_links_file_history', 'short_links', ['user_id', 'target_conversation_id', 'target_path', 'created_at'], unique=False, postgresql_where=sa.text('target_conversation_id IS NOT NULL'))
    op.create_index('ix_short_links_user_id_target_execution_id', 'short_links', ['user_id', 'target_execution_id'], unique=True, postgresql_where=sa.text('target_execution_id IS NOT NULL AND NOT revoked'))
    op.create_index('ix_short_links_user_id_target_execution_id_created_at', 'short_links', ['user_id', 'target_execution_id', 'created_at'], unique=False, postgresql_where=sa.text('target_execution_id IS NOT NULL'))
    op.create_index('ix_short_links_user_id_target_todo_id', 'short_links', ['user_id', 'target_todo_id'], unique=True, postgresql_where=sa.text('target_todo_id IS NOT NULL AND NOT revoked'))
    op.create_index('ix_short_links_user_id_target_todo_id_created_at', 'short_links', ['user_id', 'target_todo_id', 'created_at'], unique=False, postgresql_where=sa.text('target_todo_id IS NOT NULL'))
    op.create_table('link_reports',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('slug', sa.Text(), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('reporter_key', sa.Text(), nullable=False),
    sa.Column('signed_in', sa.Boolean(), nullable=False),
    sa.Column('trusted', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f('link_reports_id_object_id_check')),
    sa.CheckConstraint("reason IN ('harassment', 'illegal', 'malware', 'other', 'phishing')", name=op.f('link_reports_reason_check')),
    sa.ForeignKeyConstraint(['slug'], ['short_links.slug'], name=op.f('link_reports_slug_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('link_reports_pkey')),
    sa.UniqueConstraint('slug', 'reporter_key', name=op.f('link_reports_slug_reporter_key_key'))
    )
    op.create_table('workflow_steps',
    sa.Column('workflow_id', sa.Text(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('category', sa.Text(), server_default='general', nullable=False, comment='A label the model writes; no fixed set'),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id <> ''", name=op.f('workflow_steps_id_not_empty_check')),
    sa.ForeignKeyConstraint(['workflow_id'], ['workflows.id'], name=op.f('workflow_steps_workflow_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('workflow_id', 'position', name=op.f('workflow_steps_pkey')),
    sa.UniqueConstraint('workflow_id', 'id', name=op.f('workflow_steps_workflow_id_id_key'))
    )
    op.create_table('workflow_gate_skips',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('workflow_id', sa.Text(), nullable=False),
    sa.Column('event', sa.Text(), nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('certainty', sa.Float(), nullable=True),
    sa.CheckConstraint('certainty BETWEEN 0 AND 1', name=op.f('workflow_gate_skips_certainty_is_a_probability_check')),
    sa.ForeignKeyConstraint(['workflow_id'], ['workflows.id'], name=op.f('workflow_gate_skips_workflow_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('workflow_gate_skips_pkey'))
    )
    op.create_index('ix_workflow_gate_skips_workflow_id_id', 'workflow_gate_skips', ['workflow_id', 'id'], unique=False)
    op.create_table('bot_session_owed_reactions',
    sa.Column('session_id', sa.Text(), nullable=False),
    sa.Column('message_id', sa.Text(), nullable=False),
    sa.Column('emoji', sa.Text(), nullable=False),
    sa.Column('owed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['session_id'], ['bot_sessions.id'], name=op.f('bot_session_owed_reactions_session_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('session_id', 'message_id', 'emoji', name=op.f('bot_session_owed_reactions_pkey'))
    )
    op.create_index('ix_bot_session_owed_reactions_owed_at', 'bot_session_owed_reactions', ['owed_at'], unique=False)
    op.create_table('notification_channels',
    sa.Column('notification_id', sa.Text(), nullable=False),
    sa.Column('channel_type', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('skipped', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("channel_type IN ('conversation', 'discord', 'email', 'imessage', 'inapp', 'push', 'slack', 'telegram', 'whatsapp')", name=op.f('notification_channels_channel_type_check')),
    sa.CheckConstraint("status IN ('archived', 'delivered', 'failed', 'pending', 'read')", name=op.f('notification_channels_status_check')),
    sa.ForeignKeyConstraint(['notification_id'], ['notifications.notification_id'], name=op.f('notification_channels_notification_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('notification_id', 'channel_type', name=op.f('notification_channels_pkey'))
    )
    op.create_table('todo_subtasks',
    sa.Column('todo_id', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('completed', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['todo_id'], ['todos.id'], name=op.f('todo_subtasks_todo_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('todo_id', 'id', name=op.f('todo_subtasks_pkey')),
    sa.UniqueConstraint('todo_id', 'position', deferrable=True, initially='DEFERRED', name=op.f('todo_subtasks_todo_id_position_key'))
    )
    op.create_table('todo_references',
    sa.Column('todo_id', sa.Text(), nullable=False),
    sa.Column('referenced_todo_id', sa.Text(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['referenced_todo_id'], ['todos.id'], name=op.f('todo_references_referenced_todo_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['todo_id'], ['todos.id'], name=op.f('todo_references_todo_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('todo_id', 'referenced_todo_id', name=op.f('todo_references_pkey'))
    )
    op.create_index('ix_todo_references_referenced_todo_id', 'todo_references', ['referenced_todo_id'], unique=False)
    op.create_table('todo_inbox_desk_accounts',
    sa.Column('todo_id', sa.Text(), nullable=False),
    sa.Column('account', sa.Text(), nullable=False),
    sa.Column('processed_at', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['todo_id'], ['todos.id'], name=op.f('todo_inbox_desk_accounts_todo_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('todo_id', 'account', name=op.f('todo_inbox_desk_accounts_pkey'))
    )
    op.create_table('todo_inbox_desk_questions',
    sa.Column('todo_id', sa.Text(), nullable=False),
    sa.Column('question', sa.Text(), nullable=False),
    sa.Column('asked_on', sa.Date(), nullable=False),
    sa.CheckConstraint("question IN ('todos')", name=op.f('todo_inbox_desk_questions_question_check')),
    sa.ForeignKeyConstraint(['todo_id'], ['todos.id'], name=op.f('todo_inbox_desk_questions_todo_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('todo_id', 'question', name=op.f('todo_inbox_desk_questions_pkey'))
    )
    op.create_table('todo_trigger_subscriptions',
    sa.Column('todo_id', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('trigger_name', sa.Text(), nullable=False),
    sa.Column('account_id', sa.Text(), nullable=True, comment="GAIA's id of the one connected account whose events fire it; NULL watches every account"),
    sa.Column('conditions', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False, comment="The watch's field conditions, compared as a set and written whole with it"),
    sa.Column('match', sa.Text(), server_default='all', nullable=False),
    sa.Column('action', sa.Text(), nullable=False),
    sa.Column('cooldown_seconds', sa.Integer(), server_default='900', nullable=False),
    sa.Column('repeat_cooldown', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="Which payload fields name an event's subject and how long one subject's fire holds off its repeats, written whole; the holds are todo_watch_repeat_claims"),
    sa.Column('resolution', sa.Text(), nullable=False),
    sa.Column('composio_trigger_ids', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False),
    sa.Column('trigger_data', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False, comment="The trigger's provider-specific config, shaped by trigger_name, read whole"),
    sa.Column('gate', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='The authored or system gate (a kind-discriminated union with a condition tree), written whole; its skip count and recent skips are gate_skipped_count and todo_watch_gate_skips'),
    sa.Column('gate_skipped_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('status', sa.Text(), server_default='active', nullable=False),
    sa.Column('max_fires', sa.Integer(), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('fire_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('last_event_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("action IN ('complete', 'execute', 'notify', 'unblock')", name=op.f('todo_trigger_subscriptions_action_check')),
    sa.CheckConstraint("match IN ('all', 'any')", name=op.f('todo_trigger_subscriptions_match_check')),
    sa.CheckConstraint("trigger_name IN ('asana_task_trigger', 'calendar_event_created', 'calendar_event_starting_soon', 'github_commit_event', 'github_issue_added', 'github_pr_event', 'github_star_added', 'gmail_email_sent', 'gmail_new_message', 'gmail_poll_inbox', 'google_docs_document_deleted', 'google_docs_document_updated', 'google_docs_new_document', 'google_sheets_new_row', 'google_sheets_new_sheet', 'integration_connected', 'linear_comment_added', 'linear_issue_created', 'linear_issue_updated', 'notion_all_page_events', 'notion_new_page_in_db', 'notion_page_content_updated', 'notion_page_updated', 'sandbox_run', 'slack_channel_created', 'slack_new_message', 'todoist_new_task_created')", name=op.f('todo_trigger_subscriptions_trigger_name_check')),
    sa.CheckConstraint("resolution IN ('account', 'trigger_id')", name=op.f('todo_trigger_subscriptions_resolution_check')),
    sa.CheckConstraint("status IN ('active', 'paused')", name=op.f('todo_trigger_subscriptions_status_check')),
    sa.CheckConstraint('cooldown_seconds >= 0', name=op.f('todo_trigger_subscriptions_cooldown_seconds_not_negative_check')),
    sa.CheckConstraint('fire_count >= 0', name=op.f('todo_trigger_subscriptions_fire_count_not_negative_check')),
    sa.CheckConstraint('gate_skipped_count >= 0', name=op.f('todo_trigger_subscriptions_gate_skipped_count_not_negative_check')),
    sa.ForeignKeyConstraint(['account_id'], ['user_integration_accounts.id'], name=op.f('todo_trigger_subscriptions_account_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['todo_id'], ['todos.id'], name=op.f('todo_trigger_subscriptions_todo_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('todo_id', 'id', name=op.f('todo_trigger_subscriptions_pkey'))
    )
    op.create_index('ix_todo_trigger_subscriptions_account_id', 'todo_trigger_subscriptions', ['account_id'], unique=False, postgresql_where=sa.text('account_id IS NOT NULL'))
    op.create_index('ix_todo_trigger_subscriptions_composio_trigger_ids', 'todo_trigger_subscriptions', ['composio_trigger_ids'], unique=False, postgresql_using='gin')
    op.create_index('ix_todo_trigger_subscriptions_expires_at', 'todo_trigger_subscriptions', ['expires_at'], unique=False, postgresql_where=sa.text('expires_at IS NOT NULL'))
    op.create_index('ix_todo_trigger_subscriptions_id', 'todo_trigger_subscriptions', ['id'], unique=False)
    op.create_index('ix_todo_trigger_subscriptions_trigger_name_status', 'todo_trigger_subscriptions', ['trigger_name', 'status'], unique=False)
    op.create_table('todo_watch_gate_skips',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('todo_id', sa.Text(), nullable=False),
    sa.Column('subscription_id', sa.Text(), nullable=False),
    sa.Column('event', sa.Text(), nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('certainty', sa.Float(), nullable=True),
    sa.CheckConstraint('certainty BETWEEN 0 AND 1', name=op.f('todo_watch_gate_skips_certainty_is_a_probability_check')),
    sa.ForeignKeyConstraint(['todo_id', 'subscription_id'], ['todo_trigger_subscriptions.todo_id', 'todo_trigger_subscriptions.id'], name=op.f('todo_watch_gate_skips_todo_id_subscription_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('todo_watch_gate_skips_pkey'))
    )
    op.create_index('ix_todo_watch_gate_skips_todo_id_subscription_id_id', 'todo_watch_gate_skips', ['todo_id', 'subscription_id', 'id'], unique=False)
    op.create_table('todo_watch_repeat_claims',
    sa.Column('todo_id', sa.Text(), nullable=False),
    sa.Column('subscription_id', sa.Text(), nullable=False),
    sa.Column('subject', sa.Text(), nullable=False, comment="Digest of the subject's key fields"),
    sa.Column('claimed_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("subject <> ''", name=op.f('todo_watch_repeat_claims_subject_nonblank_check')),
    sa.ForeignKeyConstraint(['todo_id', 'subscription_id'], ['todo_trigger_subscriptions.todo_id', 'todo_trigger_subscriptions.id'], name=op.f('todo_watch_repeat_claims_todo_id_subscription_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('todo_id', 'subscription_id', 'subject', name=op.f('todo_watch_repeat_claims_pkey'))
    )
    op.create_table('user_onboarding_steps',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('step', sa.Text(), nullable=False),
    sa.Column('reached_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("step IN ('first_chat_opened', 'paid_reveal_seen', 'paywall_reached', 'questions_answered', 'started')", name=op.f('user_onboarding_steps_step_check')),
    sa.ForeignKeyConstraint(['user_id'], ['user_onboarding.user_id'], name=op.f('user_onboarding_steps_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'step', name=op.f('user_onboarding_steps_pkey'))
    )
    op.create_table('user_standing_permissions',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('scope', sa.Text(), nullable=False),
    sa.Column('todo_id', sa.Text(), nullable=True),
    sa.Column('integration', sa.Text(), nullable=True),
    sa.Column('tool', sa.Text(), nullable=True),
    sa.Column('grant', sa.Text(), nullable=False),
    sa.Column('granted_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("scope IN ('app', 'task')", name=op.f('user_standing_permissions_scope_check')),
    sa.CheckConstraint("(scope = 'task') = (todo_id IS NOT NULL)", name=op.f('user_standing_permissions_task_scope_names_its_todo_check')),
    sa.CheckConstraint('(integration IS NULL) <> (tool IS NULL)', name=op.f('user_standing_permissions_names_integration_or_tool_check')),
    sa.ForeignKeyConstraint(['todo_id', 'user_id'], ['todos.id', 'todos.user_id'], name=op.f('user_standing_permissions_todo_id_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('user_standing_permissions_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'id', name=op.f('user_standing_permissions_pkey')),
    sa.UniqueConstraint('user_id', 'scope', 'todo_id', 'integration', 'tool', name=op.f('user_standing_permissions_reach_key'), postgresql_nulls_not_distinct=True)
    )
    op.create_index('ix_user_standing_permissions_todo_id_user_id', 'user_standing_permissions', ['todo_id', 'user_id'], unique=False)
    op.create_table('user_hil_tool_overrides',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('tool_name', sa.Text(), nullable=False),
    sa.Column('ask', sa.Boolean(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('user_hil_tool_overrides_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'tool_name', name=op.f('user_hil_tool_overrides_pkey'))
    )
    op.create_table('user_nurture_events',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('step', sa.Text(), nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.CheckConstraint("status IN ('sent', 'skipped')", name=op.f('user_nurture_events_status_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('user_nurture_events_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('user_nurture_events_pkey'))
    )
    op.create_index('ix_user_nurture_events_user_id', 'user_nurture_events', ['user_id'], unique=False)
    # These reference tables created in the cycle above, so they wait for both ends to exist.
    op.create_foreign_key(
        op.f('conversations_todo_id_user_id_fkey'), 'conversations', 'todos', ['todo_id', 'user_id'], ['id', 'user_id'], ondelete='CASCADE'
    )
    op.create_foreign_key(
        op.f('conversations_workflow_id_user_id_fkey'), 'conversations', 'workflows', ['workflow_id', 'user_id'], ['id', 'user_id'], ondelete='SET NULL (workflow_id)'
    )
    op.create_foreign_key(
        op.f('user_integrations_user_id_integration_id_primary_account_id_fkey'), 'user_integrations', 'user_integration_accounts', ['user_id', 'integration_id', 'primary_account_id'], ['user_id', 'integration_id', 'id'], ondelete='SET NULL (primary_account_id)', deferrable=True, initially='DEFERRED'
    )
    op.create_foreign_key(
        op.f('workflows_source_todo_id_user_id_fkey'), 'workflows', 'todos', ['source_todo_id', 'user_id'], ['id', 'user_id'], ondelete='CASCADE'
    )
    for column, referenced, referenced_column in NOTIFICATION_DETAIL_KEYS:
        op.create_foreign_key(
            op.f(f"notifications_{column}_user_id_fkey"), "notifications", referenced,
            [column, "user_id"], [referenced_column, "user_id"],
            ondelete=_on_delete(column, "SET NULL"),
        )
    # ### end Alembic commands ###
    # A conversation has one owner, so its rows' user_id follows from conversation_id; without
    # this the planner multiplies the two filters' selectivities and picks a bitmap scan for a
    # big conversation over the backward index scan (measured: 94 ms vs under 1 ms).
    op.execute(
        f"CREATE STATISTICS {ENTRY_OWNER_STATISTICS} (mcv, dependencies) "
        "ON conversation_id, user_id FROM conversation_entries"
    )
    for statement in (*CREATE_TOUCH_FUNCTIONS, *CREATE_FUNCTIONS):
        op.execute(statement)
    for table, document_id_column in MONGO_DOCUMENT_ID.items():
        op.execute(attach_trigger(table, document_id_column))
    for table in TABLES_WITH_UPDATED_AT:
        op.execute(touch_trigger(table))

    op.create_table(
        "deploy_steps",
        sa.Column("name", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("name", name=op.f("deploy_steps_pkey")),
    )
    for table in USER_OWNED_TABLES:
        op.create_foreign_key(
            f"{table}_user_id_fkey", table, "users", ["user_id"], ["id"],
            ondelete="CASCADE", postgresql_not_valid=True,
        )
    # A chat platform session has no user of its own: its conversation's user is its owner.
    op.create_foreign_key(
        "bot_sessions_conversation_id_fkey", "bot_sessions", "conversations", ["conversation_id"],
        ["conversation_id"], ondelete="CASCADE", postgresql_not_valid=True,
    )
    for table, old, new in CONVERSATION_KEY_RENAMES:
        _breaking("renaming-column", f"ALTER TABLE {table} RENAME {old} TO {new}")
    for old, new in INDEX_RENAMES:
        _breaking("renaming-object", f"ALTER INDEX {old} RENAME TO {new}")
    for table, old, new in NOT_NULL_RENAMES:
        _breaking("renaming-object", f"ALTER TABLE {table} RENAME CONSTRAINT {old} TO {new}")
    for table, column, on_delete in CONVERSATION_KEYS:
        op.create_foreign_key(
            f"{table}_{column}_user_id_fkey", table, "conversations", [column, "user_id"],
            ["conversation_id", "user_id"], ondelete=_on_delete(column, on_delete),
            postgresql_not_valid=True,
        )
    for table, column, referenced, referenced_column in VECTOR_KEYS:
        op.create_foreign_key(
            f"{table}_{column}_user_id_fkey", table, referenced, [column, "user_id"],
            [referenced_column, "user_id"], ondelete="CASCADE", postgresql_not_valid=True,
        )
    # LangGraph's key-value store, set up at boot and never read: graphs use CatalogStore.
    # oauth_tokens held the self-managed Google OAuth path's tokens; #1738 removed that path.
    _breaking("ban-drop-table", "DROP TABLE IF EXISTS store, store_migrations, oauth_tokens")
    # mcp_credentials predates this revision and holds rows naming integrations the copy has not
    # loaded yet: NOT VALID now, validated by the transfer once every integration row exists.
    op.execute(
        "ALTER TABLE mcp_credentials ADD CONSTRAINT mcp_credentials_integration_id_fkey "
        "FOREIGN KEY (integration_id) REFERENCES integrations (integration_id) "
        "ON DELETE CASCADE NOT VALID"
    )
    op.create_index("ix_mcp_credentials_integration_id", "mcp_credentials", ["integration_id"])
    # Likewise bridge_device_mcp_servers, whose servers are custom integrations.
    op.execute(
        "ALTER TABLE bridge_device_mcp_servers ADD CONSTRAINT "
        "bridge_device_mcp_servers_integration_id_fkey "
        "FOREIGN KEY (integration_id) REFERENCES integrations (integration_id) "
        "ON DELETE CASCADE NOT VALID"
    )
    # A memory's earlier version and root name memories of the same user; a deleted one only
    # clears the reference. NOT VALID: the rows predate this revision.
    for column in ("parent_id", "root_id"):
        op.execute(
            f"ALTER TABLE memories ADD CONSTRAINT memories_{column}_user_id_fkey "
            f"FOREIGN KEY ({column}, user_id) REFERENCES memories (id, user_id) "
            f"ON DELETE SET NULL ({column}) NOT VALID"
        )
    for table, column in KEY_NOT_BLANK:
        op.create_check_constraint(
            op.f(f"{table}_{column}_nonblank_check"), table, f"{column} <> ''",
            postgresql_not_valid=table in PREDATING_TABLES,
        )
    for table, columns in FOREIGN_KEY_INDEXES:
        op.create_index(f"ix_{table}_{'_'.join(columns)}", table, list(columns))
    for table, column, comment in OLDER_COLUMN_COMMENTS:
        op.alter_column(table, column, comment=comment)
    for described in metadata.sorted_tables:
        op.execute(_comment_table_if_present(described.name, described.comment))


def downgrade() -> None:
    for table, column, _ in OLDER_COLUMN_COMMENTS:
        op.alter_column(table, column, comment=None)
    for table, columns in FOREIGN_KEY_INDEXES:
        op.drop_index(f"ix_{table}_{'_'.join(columns)}", table_name=table)
    for table, column in KEY_NOT_BLANK:
        op.drop_constraint(op.f(f"{table}_{column}_nonblank_check"), table, type_="check")
    op.drop_constraint("memories_root_id_user_id_fkey", "memories", type_="foreignkey")
    op.drop_constraint("memories_parent_id_user_id_fkey", "memories", type_="foreignkey")
    op.drop_constraint(
        "bridge_device_mcp_servers_integration_id_fkey", "bridge_device_mcp_servers", type_="foreignkey"
    )
    op.drop_index("ix_mcp_credentials_integration_id", table_name="mcp_credentials")
    op.drop_constraint("mcp_credentials_integration_id_fkey", "mcp_credentials", type_="foreignkey")
    for table, column, _, _ in VECTOR_KEYS:
        op.drop_constraint(f"{table}_{column}_user_id_fkey", table, type_="foreignkey")
    for table, column, _ in CONVERSATION_KEYS:
        op.drop_constraint(f"{table}_{column}_user_id_fkey", table, type_="foreignkey")
    for table, old, new in NOT_NULL_RENAMES:
        op.execute(f"ALTER TABLE {table} RENAME CONSTRAINT {new} TO {old}")
    for old, new in INDEX_RENAMES:
        op.execute(f"ALTER INDEX {new} RENAME TO {old}")
    for table, old, new in CONVERSATION_KEY_RENAMES:
        op.alter_column(table, new, new_column_name=old)
    op.drop_constraint("bot_sessions_conversation_id_fkey", "bot_sessions", type_="foreignkey")
    for table in USER_OWNED_TABLES:
        op.drop_constraint(f"{table}_user_id_fkey", table, type_="foreignkey")
    op.drop_table("deploy_steps")
    for table in TABLES_WITH_UPDATED_AT:
        op.execute(drop_touch_trigger(table))
    for table in MONGO_DOCUMENT_ID:
        op.execute(detach_trigger(table))
    op.execute(f"DROP STATISTICS {ENTRY_OWNER_STATISTICS}")
    for statement in DROP_FUNCTIONS:
        op.execute(statement)
    op.drop_constraint(op.f('conversations_todo_id_user_id_fkey'), 'conversations', type_='foreignkey')
    op.drop_constraint(op.f('conversations_workflow_id_user_id_fkey'), 'conversations', type_='foreignkey')
    op.drop_constraint(op.f('workflows_source_todo_id_user_id_fkey'), 'workflows', type_='foreignkey')
    op.drop_constraint(op.f('user_integrations_user_id_integration_id_primary_account_id_fkey'), 'user_integrations', type_='foreignkey')
    for column, _, _ in NOTIFICATION_DETAIL_KEYS:
        op.drop_constraint(op.f(f"notifications_{column}_user_id_fkey"), "notifications", type_="foreignkey")
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_table('user_onboarding_steps')
    op.drop_index('ix_user_nurture_events_user_id', table_name='user_nurture_events')
    op.drop_table('user_nurture_events')
    op.drop_table('user_hil_tool_overrides')
    op.drop_table('user_standing_permissions')
    op.drop_index('ix_todo_watch_gate_skips_todo_id_subscription_id_id', table_name='todo_watch_gate_skips')
    op.drop_table('todo_watch_gate_skips')
    op.drop_table('todo_watch_repeat_claims')
    op.drop_index('ix_todo_trigger_subscriptions_trigger_name_status', table_name='todo_trigger_subscriptions')
    op.drop_index('ix_todo_trigger_subscriptions_id', table_name='todo_trigger_subscriptions')
    op.drop_index('ix_todo_trigger_subscriptions_expires_at', table_name='todo_trigger_subscriptions', postgresql_where=sa.text('expires_at IS NOT NULL'))
    op.drop_index('ix_todo_trigger_subscriptions_composio_trigger_ids', table_name='todo_trigger_subscriptions', postgresql_using='gin')
    op.drop_index('ix_todo_trigger_subscriptions_account_id', table_name='todo_trigger_subscriptions', postgresql_where=sa.text('account_id IS NOT NULL'))
    op.drop_table('todo_trigger_subscriptions')
    op.drop_index('ix_todo_references_referenced_todo_id', table_name='todo_references')
    op.drop_table('todo_references')
    op.drop_table('todo_subtasks')
    op.drop_table('todo_inbox_desk_questions')
    op.drop_table('todo_inbox_desk_accounts')
    op.drop_table('notification_channels')
    op.drop_index('ix_bot_session_owed_reactions_owed_at', table_name='bot_session_owed_reactions')
    op.drop_table('bot_session_owed_reactions')
    op.drop_index('ix_workflow_gate_skips_workflow_id_id', table_name='workflow_gate_skips')
    op.drop_table('workflow_gate_skips')
    op.drop_table('workflow_steps')
    op.drop_table('link_reports')
    op.drop_index('ix_short_links_user_id_short_id', table_name='short_links', postgresql_where=sa.text('NOT revoked AND short_id IS NOT NULL'))
    op.drop_index('ix_short_links_user_id_target_todo_id_created_at', table_name='short_links', postgresql_where=sa.text('target_todo_id IS NOT NULL'))
    op.drop_index('ix_short_links_user_id_target_todo_id', table_name='short_links', postgresql_where=sa.text('target_todo_id IS NOT NULL AND NOT revoked'))
    op.drop_index('ix_short_links_user_id_target_execution_id_created_at', table_name='short_links', postgresql_where=sa.text('target_execution_id IS NOT NULL'))
    op.drop_index('ix_short_links_user_id_target_execution_id', table_name='short_links', postgresql_where=sa.text('target_execution_id IS NOT NULL AND NOT revoked'))
    op.drop_index('ix_short_links_file_history', table_name='short_links', postgresql_where=sa.text('target_conversation_id IS NOT NULL'))
    op.drop_index('ix_short_links_user_id_target_conversation_id_target_path', table_name='short_links', postgresql_where=sa.text('NOT revoked'))
    op.drop_index('ix_short_links_user_id_target_briefing_id_created_at', table_name='short_links', postgresql_where=sa.text('target_briefing_id IS NOT NULL'))
    op.drop_index('ix_short_links_user_id_target_briefing_id', table_name='short_links', postgresql_where=sa.text('target_briefing_id IS NOT NULL AND NOT revoked'))
    op.drop_index('ix_short_links_user_id_target_artifact_id_created_at', table_name='short_links', postgresql_where=sa.text('target_artifact_id IS NOT NULL'))
    op.drop_index('ix_short_links_user_id_target_artifact_id', table_name='short_links', postgresql_where=sa.text('target_artifact_id IS NOT NULL AND NOT revoked'))
    op.drop_index('ix_short_links_user_id', table_name='short_links')
    op.drop_index('ix_short_links_snapshot_content_id', table_name='short_links', postgresql_where=sa.text('snapshot_content_id IS NOT NULL'))
    op.drop_table('short_links')
    op.drop_index('ix_waits_user_id_waiter_workflow_id', table_name='waits', postgresql_where=sa.text('waiter_workflow_id IS NOT NULL'))
    op.drop_index('ix_waits_user_id_waiter_todo_id', table_name='waits', postgresql_where=sa.text('waiter_todo_id IS NOT NULL'))
    op.drop_index('ix_waits_user_id_waiter_conversation_id', table_name='waits', postgresql_where=sa.text('waiter_conversation_id IS NOT NULL'))
    op.drop_index('ix_waits_user_id_subject_conversation_id', table_name='waits', postgresql_where=sa.text('subject_conversation_id IS NOT NULL'))
    op.drop_index('ix_waits_user_id_subject_draft_id', table_name='waits', postgresql_where=sa.text('subject_draft_id IS NOT NULL'))
    op.drop_index('ix_waits_user_id_subject_workflow_id', table_name='waits', postgresql_where=sa.text('subject_workflow_id IS NOT NULL'))
    op.drop_index('ix_waits_user_id_subject_integration_id', table_name='waits', postgresql_where=sa.text('subject_integration_id IS NOT NULL'))
    op.drop_index('ix_waits_created_at', table_name='waits')
    op.drop_table('waits')
    op.drop_index('ix_llm_calls_workflow_id_user_id', table_name='llm_calls', postgresql_where=sa.text('workflow_id IS NOT NULL'))
    op.drop_index('ix_llm_calls_workflow_execution_id_user_id', table_name='llm_calls', postgresql_where=sa.text('workflow_execution_id IS NOT NULL'))
    op.drop_index('ix_llm_calls_user_id_created_at', table_name='llm_calls')
    op.drop_index('ix_llm_calls_created_at', table_name='llm_calls')
    op.drop_index('ix_llm_calls_conversation_id_user_id_cause_seq', table_name='llm_calls')
    op.drop_index('ix_llm_calls_charged_user_id_created_at', table_name='llm_calls', postgresql_where=sa.text('charge_to_budget'))
    op.drop_index('ix_llm_calls_backfill_key', table_name='llm_calls', postgresql_where=sa.text('backfill_key IS NOT NULL'))
    op.drop_table('llm_calls')
    op.drop_index('ix_workflow_executions_workflow_id_user_id_started_at', table_name='workflow_executions')
    op.drop_index('ix_workflow_executions_with_trace', table_name='workflow_executions', postgresql_where=sa.text(TRACED_RUN))
    op.drop_index('ix_workflow_executions_workflow_id_status', table_name='workflow_executions')
    op.drop_index('ix_workflow_executions_user_id_started_at', table_name='workflow_executions')
    op.drop_index('ix_workflow_executions_conversation_id', table_name='workflow_executions', postgresql_where=sa.text('conversation_id IS NOT NULL'))
    op.drop_table('workflow_executions')
    op.drop_index('ix_user_onboarding_personalization_pending_updated_at', table_name='user_onboarding', postgresql_where=sa.text("phase = 'personalization_pending'"))
    op.drop_table('user_onboarding')
    op.drop_table('user_integration_accounts')
    op.drop_index('ix_pending_brief_items_workflow_id_user_id', table_name='pending_brief_items', postgresql_where=sa.text('workflow_id IS NOT NULL'))
    op.drop_index('ix_pending_brief_items_user_id_created_at', table_name='pending_brief_items')
    op.drop_index('ix_pending_brief_items_todo_id_user_id', table_name='pending_brief_items', postgresql_where=sa.text('todo_id IS NOT NULL'))
    op.drop_index('ix_pending_brief_items_created_at', table_name='pending_brief_items')
    op.drop_table('pending_brief_items')
    op.drop_index('ix_todos_workflow_id', table_name='todos', postgresql_where=sa.text('workflow_id IS NOT NULL'))
    op.drop_index('ix_todos_user_id_priority_created_at', table_name='todos')
    op.drop_index('ix_todos_user_id_external_ref_source_created_at', table_name='todos', postgresql_where=sa.text('external_ref_source IS NOT NULL'))
    op.drop_index('ix_todos_user_id_external_ref_source_completed_at', table_name='todos', postgresql_where=sa.text('external_ref_source IS NOT NULL'))
    op.drop_index('ix_todos_user_id_external_ref_open', table_name='todos', postgresql_where=sa.text('external_ref_id IS NOT NULL AND completed = false'))
    op.drop_index('ix_todos_user_id_due_date_created_at', table_name='todos', postgresql_where=sa.text('due_date IS NOT NULL'))
    op.drop_index('ix_todos_user_id_due_date', table_name='todos')
    op.drop_index('ix_todos_user_id_created_at', table_name='todos')
    op.drop_index('ix_todos_user_id_completed_due_date', table_name='todos')
    op.drop_index('ix_todos_user_id_completed_created_at', table_name='todos')
    op.drop_index('ix_todos_user_id_completed_completed_at', table_name='todos')
    op.drop_index('ix_todos_source_conversation_id', table_name='todos', postgresql_where=sa.text('source_conversation_id IS NOT NULL'))
    op.drop_index('ix_todos_scheduled_at_gaia_retry_count', table_name='todos', postgresql_where=sa.text('completed = false AND pause_reason IS NULL'))
    op.drop_index('ix_todos_project_id_due_date', table_name='todos')
    op.drop_index('ix_todos_project_id_completed', table_name='todos')
    op.drop_index('ix_todos_parent_todo_id_completed', table_name='todos', postgresql_where=sa.text('parent_todo_id IS NOT NULL'))
    op.drop_index('ix_todos_labels', table_name='todos', postgresql_using='gin')
    op.drop_table('todos')
    op.drop_index('ix_scouts_recipe_id', table_name='scouts', postgresql_where=sa.text('recipe_id IS NOT NULL'))
    op.drop_table('scouts')
    op.drop_index('ix_scout_recipe_failures_user_id', table_name='scout_recipe_failures')
    op.drop_table('scout_recipe_failures')
    op.drop_index('ix_reminders_user_id_status', table_name='reminders')
    op.drop_index('ix_reminders_status_scheduled_at', table_name='reminders')
    op.drop_index('ix_reminders_source_conversation_id', table_name='reminders', postgresql_where=sa.text('source_conversation_id IS NOT NULL'))
    op.drop_index('ix_reminders_scheduled_at', table_name='reminders')
    op.drop_table('reminders')
    op.drop_index('ix_playbooks_user_id', table_name='playbooks')
    op.drop_table('playbooks')
    op.drop_index('ix_notifications_user_id_status_created_at', table_name='notifications')
    op.drop_index('ix_notifications_user_id_created_at', table_name='notifications')
    op.drop_index('ix_notifications_request_conversation_id', table_name='notifications', postgresql_where=sa.text('request_conversation_id IS NOT NULL'))
    op.drop_index('ix_notifications_created_at', table_name='notifications')
    op.drop_table('notifications')
    op.drop_index('ix_files_user_id_conversation_id', table_name='files')
    op.drop_index('ix_files_conversation_id', table_name='files')
    op.drop_table('files')
    op.drop_index('ix_conversation_entries_user_id_reply_id', table_name='conversation_entries', postgresql_where=sa.text('reply_id IS NOT NULL'))
    op.drop_index('ix_conversation_entries_user_id_kind_at', table_name='conversation_entries')
    op.drop_index('ix_conversation_entries_user_id_entry_id', table_name='conversation_entries')
    op.drop_index('ix_conversation_entries_user_id_at_pinned', table_name='conversation_entries', postgresql_where=sa.text('pinned'))
    op.drop_index('ix_conversation_entries_at_outputs_to_drop', table_name='conversation_entries', postgresql_where=sa.text('NOT outputs_dropped AND jsonb_array_length(tool_data) > 0'))
    op.drop_table('conversation_entries')
    op.drop_table('briefing_state_shuffle_bags')
    op.drop_index('ix_bot_sessions_updated_at', table_name='bot_sessions')
    op.drop_index('ix_bot_sessions_platform_platform_user_id', table_name='bot_sessions')
    op.drop_index('ix_bot_sessions_conversation_id', table_name='bot_sessions')
    op.drop_table('bot_sessions')
    op.drop_index('ix_artifacts_user_id_created_at', table_name='artifacts')
    op.drop_table('artifacts')
    op.drop_index('ix_approval_ledger_user_id_outcome_created_at', table_name='approval_ledger')
    op.drop_index('ix_approval_ledger_pending_tool_name_created_at', table_name='approval_ledger', postgresql_where=sa.text('outcome IS NULL'))
    op.drop_index('ix_approval_ledger_owner_run_type_owner_id_created_at', table_name='approval_ledger')
    op.drop_index('ix_approval_ledger_live_conversation_id_fingerprint', table_name='approval_ledger', postgresql_where=sa.text("outcome IS NULL OR (outcome = 'approved' AND action IS NULL)"))
    op.drop_index('ix_approval_ledger_delivering_since', table_name='approval_ledger', postgresql_where=sa.text('delivering_since IS NOT NULL'))
    op.drop_index('ix_approval_ledger_conversation_id_outcome', table_name='approval_ledger')
    op.drop_index('ix_approval_ledger_action_executing_started_at', table_name='approval_ledger')
    op.drop_table('approval_ledger')
    op.drop_index('ix_workflows_user_id_updated_at', table_name='workflows')
    op.drop_index('ix_workflows_user_id_system_workflow_key', table_name='workflows', postgresql_nulls_not_distinct=True, postgresql_where=sa.text('system_workflow_key IS NOT NULL'))
    op.drop_index('ix_workflows_user_id_created_at', table_name='workflows')
    op.drop_index('ix_workflows_user_id_activated_trigger_type', table_name='workflows')
    op.drop_index('ix_workflows_user_id_activated_created_at', table_name='workflows')
    op.drop_index('ix_workflows_explore', table_name='workflows', postgresql_where=sa.text('is_explore IS TRUE'))
    op.drop_index('ix_workflows_trigger_composio_trigger_ids', table_name='workflows', postgresql_using='gin')
    op.drop_index('ix_workflows_source_todo_id', table_name='workflows', postgresql_where=sa.text('source_todo_id IS NOT NULL'))
    op.drop_index('ix_workflows_slug', table_name='workflows', postgresql_where=sa.text('is_public AND slug IS NOT NULL'))
    op.drop_index('ix_workflows_is_public_created_at', table_name='workflows')
    op.drop_index('ix_workflows_created_by', table_name='workflows', postgresql_where=sa.text('created_by IS NOT NULL'))
    op.drop_index('ix_workflows_activated_trigger_type_trigger_next_run', table_name='workflows')
    op.drop_table('workflows')
    op.drop_table('user_platform_links')
    op.drop_index('ix_user_integrations_user_id_status_created_at', table_name='user_integrations')
    op.drop_index('ix_user_integrations_user_id_created_at', table_name='user_integrations')
    op.drop_index('ix_user_integrations_integration_id_user_id', table_name='user_integrations')
    op.drop_table('user_integrations')
    op.drop_index('ix_user_instructions_integration_id', table_name='user_instructions')
    op.drop_table('user_instructions')
    op.drop_index('ix_usage_snapshots_user_id_snapshot_date', table_name='usage_snapshots')
    op.drop_index('ix_usage_snapshots_user_id_created_at', table_name='usage_snapshots')
    op.drop_index('ix_usage_snapshots_created_at', table_name='usage_snapshots')
    op.drop_table('usage_snapshots')
    op.drop_index('ix_support_requests_user_id_created_at', table_name='support_requests')
    op.drop_table('support_requests')
    op.drop_index('ix_subscriptions_user_id_status', table_name='subscriptions')
    op.drop_index('ix_subscriptions_user_id_created_at', table_name='subscriptions')
    op.drop_index('ix_subscriptions_status', table_name='subscriptions')
    op.drop_table('subscriptions')
    op.drop_index('ix_skills_user_id_installed_at', table_name='skills')
    op.drop_index('ix_skills_integration_id_enabled_user_id', table_name='skills')
    op.drop_table('skills')
    op.drop_index('ix_signal_memory_last_seen', table_name='signal_memory')
    op.drop_table('signal_memory')
    op.drop_index('ix_scout_recipes_user_id', table_name='scout_recipes', postgresql_where=sa.text('user_id IS NOT NULL'))
    op.drop_table('scout_recipes')
    op.drop_index('ix_projects_user_id_name', table_name='projects')
    op.drop_index('uq_projects_user_id_inbox', table_name='projects', postgresql_where=sa.text('is_default'))
    op.drop_index('ix_projects_user_id_created_at', table_name='projects')
    op.drop_table('projects')
    op.drop_index('ix_pending_platform_registrations_user_id_platform', table_name='pending_platform_registrations')
    op.drop_index('ix_pending_platform_registrations_created_at', table_name='pending_platform_registrations')
    op.drop_table('pending_platform_registrations')
    op.drop_index('ix_notes_user_id_created_at', table_name='notes')
    op.drop_table('notes')
    op.drop_index('ix_integrations_source_is_public_created_at', table_name='integrations')
    op.drop_table('integration_tools')
    op.drop_index('ix_integrations_slug', table_name='integrations', postgresql_where=sa.text('slug IS NOT NULL AND is_public'))
    op.drop_index('ix_integrations_created_by_mcp_server_url_normalized', table_name='integrations', postgresql_where=sa.text("source = 'custom' AND mcp_server_url_normalized IS NOT NULL"))
    op.drop_index('ix_integrations_created_by', table_name='integrations', postgresql_where=sa.text('created_by IS NOT NULL'))
    op.drop_index('ix_integrations_category', table_name='integrations')
    op.drop_table('tool_output_shapes')
    op.drop_table('integrations')
    op.drop_index('ix_email_verdicts_created_at', table_name='email_verdicts')
    op.drop_table('email_verdicts')
    op.drop_index('ix_e2b_sandboxes_template_id_state', table_name='e2b_sandboxes')
    op.drop_index('ix_e2b_sandboxes_last_used_at', table_name='e2b_sandboxes')
    op.drop_table('e2b_sandboxes')
    op.drop_index('ix_device_tokens_user_id_is_active', table_name='device_tokens')
    op.drop_table('device_tokens')
    op.drop_index('ix_conversations_user_id_todo_id', table_name='conversations', postgresql_where=sa.text('todo_id IS NOT NULL'))
    op.drop_index('ix_conversations_user_id_starred_created_at', table_name='conversations')
    op.drop_index('ix_conversations_user_id_created_at', table_name='conversations')
    op.drop_index('ix_conversations_todo_id', table_name='conversations')
    op.drop_index('ix_conversations_sweep_due', table_name='conversations', postgresql_where=sa.text('has_unsettled_waking OR has_work'))
    op.drop_table('conversations')
    op.drop_index(op.f('ix_composio_toolkits_created_by'), table_name='composio_toolkits')
    op.drop_table('composio_toolkits')
    op.drop_index('ix_checkout_sessions_user_id_created_at', table_name='checkout_sessions')
    op.drop_table('checkout_sessions')
    op.drop_table('calendar')
    op.drop_index('ix_browser_tasks_user_id_handoff_domain_created_at', table_name='browser_tasks')
    op.drop_index('ix_browser_tasks_user_id_created_at', table_name='browser_tasks')
    op.drop_index('ix_browser_tasks_user_id_conversation_id', table_name='browser_tasks')
    op.drop_table('browser_tasks')
    op.drop_index('ix_browser_profiles_updated_at', table_name='browser_profiles')
    op.drop_table('browser_profiles')
    op.drop_index('ix_briefings_edition_key', table_name='briefings')
    op.drop_index('ix_briefings_created_at', table_name='briefings')
    op.drop_table('briefings')
    op.drop_table('briefing_state')
    op.drop_index('ix_auth_invites_created_by', table_name='auth_invites')
    op.drop_table('auth_invites')
    op.drop_index('ix_auth_credentials_slot', table_name='auth_credentials', postgresql_where=sa.text('slot IS NOT NULL'))
    op.drop_table('auth_credentials')
    op.drop_index('ix_processed_webhooks_user_id_occurred_at', table_name='processed_webhooks')
    op.drop_index('ix_processed_webhooks_processed_at_claimed', table_name='processed_webhooks', postgresql_where=sa.text("status = 'processing'"))
    op.drop_index('ix_processed_webhooks_processed_at', table_name='processed_webhooks')
    op.drop_index('ix_outbox_user_id', table_name='outbox')
    op.drop_index('ix_outbox_updated_at_done', table_name='outbox', postgresql_where=sa.text("status = 'done'"))
    op.drop_index('ix_outbox_run_after_pending', table_name='outbox', postgresql_where=sa.text("status = 'pending'"))
    op.drop_index('ix_outbox_ordering_key_seq_pending', table_name='outbox', postgresql_where=sa.text("status = 'pending'"))
    op.drop_table('outbox')
    op.drop_table('processed_webhooks')
    op.drop_index('ix_users_last_inactive_email_sent', table_name='users', postgresql_where=sa.text('last_inactive_email_sent IS NOT NULL'))
    op.drop_index('ix_users_last_active_at_created_at', table_name='users')
    op.drop_index('ix_users_created_at', table_name='users')
    op.drop_table('users')
    op.drop_index('ix_tool_read_only_verdicts_classified_at', table_name='tool_read_only_verdicts')
    op.drop_table('tool_read_only_verdicts')
    op.drop_index('ix_subscription_plans_name_duration', table_name='subscription_plans')
    op.drop_index('ix_subscription_plans_is_active_amount', table_name='subscription_plans')
    op.drop_index('ix_subscription_plans_dodo_product_id', table_name='subscription_plans', postgresql_where=sa.text('dodo_product_id IS NOT NULL'))
    op.drop_table('subscription_plans')
    op.drop_table('search_urls')
    op.drop_index('ix_row_changes_changed_at', table_name='row_changes')
    op.drop_table('row_changes')
    op.drop_table('provider_credentials')
    op.drop_table('instance_settings')
    op.drop_table('hil_tool_risk')
    # ### end Alembic commands ###
