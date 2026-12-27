"""Create the tasks tables: one task whoever does it, and a row for everything that starts one.

They replace todos, workflows and reminders. The next revision fills them; nothing here touches the old tables.

Revision ID: 0049_tasks
Revises: 0048_experience_cap
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.db.tables.touch import touch_trigger

revision: str = '0049_tasks'
down_revision: str | Sequence[str] | None = '0048_experience_cap'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The tables whose updated_at the shared trigger keeps.
_TOUCHED = (
    "task_templates",
    "tasks",
    "task_checklist",
    "task_documents",
    "task_triggers",
    "task_runs",
    "task_watches",
    "task_webhooks",
)
#: What the outbox could owe before this.
_EFFECTS = (
    "account_deletion",
    "account_deletion_email",
    "apple_ended_email",
    "email",
    "inbox_desk_provision",
    "paid_person_sync",
    "provider_account_revoke",
    "seller_overlap",
    "subscription_welcome_email",
    "subscription_workflow_sync",
    "support_emails",
)
_BRIEF_SOURCES = ("ask", "todo", "workflow")


_PLAYBOOK_REASONS = (
    "heal",
    "heal_attempts_exhausted",
    "lookup_failed",
    "no_playbook",
    "replay_stopped",
    "replay_suspect",
    "stale_workflow_hash",
    "stopped_by_user",
    "wait_met",
    "workflow_hash_match",
)
_WAITERS = ("chat", "todo", "workflow")
_OWNERS = ("connected_app", "todo", "workflow")


def _breaking(rule: str, statement: str) -> None:
    """Run a change squawk flags for old clients: the code that read it ships with this revision."""
    op.execute(f"-- squawk-ignore {rule}\n{statement}")


def _shape_waiter(kinds: tuple[str, ...]) -> None:
    """Hold a wait to exactly one waiter, in the column of its kind."""
    columns = {
        kind: "waiter_conversation_id" if kind == "chat" else f"waiter_{kind}_id" for kind in kinds
    }
    only = " AND ".join(f"(waiter = '{kind}' OR {name} IS NULL)" for kind, name in columns.items())
    _breaking("ban-drop-constraint", "ALTER TABLE waits DROP CONSTRAINT waits_waiter_shape_check")
    op.create_check_constraint(
        op.f("waits_waiter_shape_check"),
        "waits",
        f"num_nonnulls({', '.join(columns.values())}) = 1 AND {only}",
    )


def _admit(table: str, column: str, values: tuple[str, ...]) -> None:
    """Make values the only ones a column may hold."""
    name = f"{table}_{column}_check"
    names = ", ".join(f"'{value}'" for value in sorted(values))
    _breaking("ban-drop-constraint", f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.create_check_constraint(op.f(name), table, f"{column} IN ({names})")


def upgrade() -> None:
    op.create_table('task_templates',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=True, comment='The owning user; NULL for a row GAIA itself owns'),
    sa.Column('slug', sa.Text(), nullable=True, comment="This row's own handle; it references nothing"),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('summary', sa.Text(), server_default='', nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('icon', sa.Text(), nullable=True),
    sa.Column('icon_color', sa.Text(), nullable=True),
    sa.Column('trigger', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='The trigger a copy starts with, checked as a new trigger when it is copied'),
    sa.Column('delivery', sa.Text(), server_default='now', nullable=False),
    sa.Column('categories', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False),
    sa.Column('is_featured', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("delivery IN ('brief', 'now', 'silent')", name=op.f('task_templates_delivery_check')),
    sa.CheckConstraint("icon_color ~ '^#[0-9a-f]{6}$'", name=op.f('task_templates_icon_color_hex_check')),
    sa.CheckConstraint("id <> ''", name=op.f('task_templates_id_nonblank_check')),
    sa.CheckConstraint("slug <> ''", name=op.f('task_templates_slug_nonblank_check')),
    sa.CheckConstraint("title <> ''", name=op.f('task_templates_title_nonblank_check')),
    sa.CheckConstraint('user_id IS NULL OR NOT is_featured', name=op.f('task_templates_only_gaia_is_featured_check')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('task_templates_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('task_templates_pkey')),
    sa.UniqueConstraint('slug', name=op.f('task_templates_slug_key')),
    comment="A task people can copy from Explore: GAIA's own when it has no author."
    )
    op.create_index('ix_task_templates_is_featured_published_at', 'task_templates', [sa.literal_column('is_featured DESC'), sa.literal_column('published_at DESC'), 'id'], unique=False)
    op.create_index('ix_task_templates_user_id', 'task_templates', ['user_id'], unique=False)
    op.create_table('task_template_apps',
    sa.Column('template_id', sa.Text(), nullable=False),
    sa.Column('integration_id', sa.Text(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['integration_id'], ['integrations.integration_id'], name=op.f('task_template_apps_integration_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['template_id'], ['task_templates.id'], name=op.f('task_template_apps_template_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('template_id', 'integration_id', name=op.f('task_template_apps_pkey')),
    comment="An app a template's copies will use."
    )
    op.create_index('ix_task_template_apps_integration_id', 'task_template_apps', ['integration_id'], unique=False)
    op.create_table('tasks',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('assignee', sa.Text(), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('body', sa.Text(), nullable=True, comment="The user's note on their own task, or what GAIA is to do on its"),
    sa.Column('priority', sa.Text(), server_default='none', nullable=False),
    sa.Column('parent_id', sa.Text(), nullable=True),
    sa.Column('level', sa.Integer(), sa.Computed('CASE WHEN parent_id IS NULL THEN 0 ELSE 1 END', persisted=True), nullable=False, comment="0 for a task, 1 for a subtask; a subtask's parent must be 0, so nesting stops there"),
    sa.Column('parent_level', sa.Integer(), sa.Computed('CASE WHEN parent_id IS NULL THEN NULL ELSE 0 END', persisted=True), nullable=True),
    sa.Column('is_reminder', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('due_on', sa.Date(), nullable=True),
    sa.Column('due_time', sa.Time(), nullable=True, comment="The user's wall clock; NULL is a date without a time"),
    sa.Column('due_timezone', sa.Text(), nullable=True),
    sa.Column('due_at', sa.DateTime(timezone=True), sa.Computed("timezone(due_timezone, due_on + coalesce(due_time, TIME '23:59'))", persisted=True), nullable=True),
    sa.Column('reminded_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('reminder_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('last_done_at', sa.DateTime(timezone=True), nullable=True, comment='When the user last ticked a repeating to-do'),
    sa.Column('done_until', sa.DateTime(timezone=True), nullable=True, comment='A ticked repeating to-do is done until this, its next time'),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_by', sa.Text(), nullable=True),
    sa.Column('paused_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('pause_reason', sa.Text(), nullable=True, comment='Why GAIA paused it; NULL on a paused task means the user switched it off'),
    sa.Column('waiting_on', sa.Text(), nullable=True),
    sa.Column('waiting_for', sa.Text(), nullable=True, comment='What GAIA waits for, in a few words the panel shows'),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('tidy_asked_at', sa.DateTime(timezone=True), nullable=True, comment='When GAIA last asked whether a task nobody touches is still wanted'),
    sa.Column('kept_until', sa.DateTime(timezone=True), nullable=True, comment='The user said to keep it, so it is not asked about before this'),
    sa.Column('delivery', sa.Text(), server_default='now', nullable=False),
    sa.Column('delivery_channel', sa.Text(), nullable=True, comment="NULL follows the user's default chat, whatever it becomes"),
    sa.Column('reads_only_from_apps', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('icon', sa.Text(), nullable=True),
    sa.Column('icon_color', sa.Text(), nullable=True),
    sa.Column('flags', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False),
    sa.Column('suggestion', sa.Text(), nullable=True, comment="The one thing GAIA offers to take off the user's to-do"),
    sa.Column('seen_run_id', sa.Text(), nullable=True),
    sa.Column('origin', sa.Text(), nullable=True),
    sa.Column('system_key', sa.Text(), nullable=True),
    sa.Column('template_id', sa.Text(), nullable=True),
    sa.Column('source_conversation_id', sa.Text(), nullable=True),
    sa.Column('worded_through_seq', sa.Integer(), server_default='0', nullable=True, comment="The last log entry of source_conversation_id when GAIA wrote the title; NULL while it is the user's or our code's. The default trusts nothing"),
    sa.Column('title_they_wrote', sa.Text(), nullable=True, comment="The title the user or our code last gave it, kept once GAIA renames it; NULL while the title is still theirs, and when GAIA named it from the start"),
    sa.Column('last_answer', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='What the user last answered to what it asked, and in which chat; NULL once they take that back'),
    sa.Column('external_ref_source', sa.Text(), nullable=True),
    sa.Column('external_ref_id', sa.Text(), nullable=True, comment='An id the integration the row names issues; not a row of ours'),
    sa.Column('external_ref_account', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('activity_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False, comment='When the user or GAIA last acted on it'),
    sa.Column('is_live', sa.Boolean(), sa.Computed('completed_at IS NULL AND paused_at IS NULL', persisted=True), nullable=False, comment='Neither done nor off; only a live task may have anything scheduled'),
    sa.CheckConstraint("NOT (assignee = 'gaia') OR (NOT is_reminder AND suggestion IS NULL AND done_until IS NULL)", name=op.f('tasks_user_only_columns_check')),
    sa.CheckConstraint("assignee = 'gaia' OR (waiting_on IS NULL AND NOT reads_only_from_apps AND icon IS NULL AND system_key IS NULL)", name=op.f('tasks_gaia_only_columns_check')),
    sa.CheckConstraint("assignee IN ('gaia', 'user')", name=op.f('tasks_assignee_check')),
    sa.CheckConstraint("body <> ''", name=op.f('tasks_body_nonblank_check')),
    sa.CheckConstraint("completed_by IN ('gaia', 'system', 'trigger', 'user')", name=op.f('tasks_completed_by_check')),
    sa.CheckConstraint("delivery IN ('brief', 'now', 'silent')", name=op.f('tasks_delivery_check')),
    sa.CheckConstraint("delivery_channel IN ('discord', 'email', 'imessage', 'inapp', 'mobile', 'slack', 'telegram', 'whatsapp')", name=op.f('tasks_delivery_channel_check')),
    sa.CheckConstraint("delivery_channel IS NULL OR delivery = 'now'", name=op.f('tasks_delivery_channel_only_now_check')),
    sa.CheckConstraint("external_ref_id <> ''", name=op.f('tasks_external_ref_id_not_empty_check')),
    sa.CheckConstraint("external_ref_source IN ('app_learner', 'gmail_thread', 'inbox_desk')", name=op.f('tasks_external_ref_source_check')),
    sa.CheckConstraint("flags <@ ARRAY['action_needed', 'needs_reply', 'waiting_for_reply']::text[]", name=op.f('tasks_flags_check')),
    sa.CheckConstraint("icon_color ~ '^#[0-9a-f]{6}$'", name=op.f('tasks_icon_color_hex_check')),
    sa.CheckConstraint("origin IN ('app', 'chat', 'system', 'template')", name=op.f('tasks_origin_check')),
    sa.CheckConstraint("pause_reason IN ('integration_expired', 'integration_never_connected', 'invalid_schedule', 'member_removed', 'owner_not_found', 'subscription_lapsed', 'trigger_retired', 'user_dormant')", name=op.f('tasks_pause_reason_check')),
    sa.CheckConstraint("priority IN ('high', 'low', 'medium', 'none')", name=op.f('tasks_priority_check')),
    sa.CheckConstraint("suggestion <> ''", name=op.f('tasks_suggestion_nonblank_check')),
    sa.CheckConstraint("title <> ''", name=op.f('tasks_title_nonblank_check')),
    sa.CheckConstraint("title_they_wrote <> ''", name=op.f('tasks_title_they_wrote_nonblank_check')),
    sa.CheckConstraint("waiting_for <> ''", name=op.f('tasks_waiting_for_nonblank_check')),
    sa.CheckConstraint("waiting_on IN ('event', 'sub_todos', 'time', 'unplanned')", name=op.f('tasks_waiting_on_check')),
    sa.CheckConstraint('(due_on IS NULL) = (due_timezone IS NULL) AND (due_time IS NULL OR due_on IS NOT NULL)', name=op.f('tasks_due_whole_check')),
    sa.CheckConstraint('(external_ref_source IS NULL) = (external_ref_id IS NULL) AND (external_ref_account IS NULL OR external_ref_id IS NOT NULL)', name=op.f('tasks_external_ref_whole_check')),
    sa.CheckConstraint('(last_done_at IS NULL) = (done_until IS NULL) AND done_until > last_done_at', name=op.f('tasks_ticked_until_later_check')),
    sa.CheckConstraint('char_length(title) <= 200', name=op.f('tasks_title_length_check')),
    sa.CheckConstraint('completed_at IS NULL OR waiting_on IS NULL', name=op.f('tasks_done_waits_on_nothing_check')),
    sa.CheckConstraint('title_they_wrote IS NULL OR worded_through_seq IS NOT NULL', name=op.f('tasks_title_they_wrote_only_once_renamed_check')),
    sa.CheckConstraint('completed_by IS NULL OR completed_at IS NOT NULL', name=op.f('tasks_completer_only_when_done_check')),
    sa.CheckConstraint('pause_reason IS NULL OR paused_at IS NOT NULL', name=op.f('tasks_pause_reason_only_while_paused_check')),
    sa.CheckConstraint('reminder_count >= 0', name=op.f('tasks_reminder_count_not_negative_check')),
    sa.CheckConstraint('waiting_for IS NULL OR waiting_on IS NOT NULL', name=op.f('tasks_waiting_for_needs_a_wait_check')),
    sa.ForeignKeyConstraint(['parent_id', 'user_id', 'parent_level'], ['tasks.id', 'tasks.user_id', 'tasks.level'], name=op.f('tasks_parent_id_user_id_parent_level_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['source_conversation_id', 'user_id'], ['conversations.conversation_id', 'conversations.user_id'], name=op.f('tasks_source_conversation_id_user_id_fkey'), ondelete='SET NULL (source_conversation_id)'),
    sa.ForeignKeyConstraint(['template_id'], ['task_templates.id'], name=op.f('tasks_template_id_fkey'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('tasks_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('tasks_pkey')),
    sa.UniqueConstraint('id', 'user_id', 'is_live', name=op.f('tasks_id_user_id_is_live_key')),
    sa.UniqueConstraint('id', 'user_id', 'level', name=op.f('tasks_id_user_id_level_key')),
    sa.UniqueConstraint('id', 'user_id', name=op.f('tasks_id_user_id_key')),
    comment="One thing to do: the user's own to-do or reminder, or work GAIA does for them."
    )
    op.create_index('ix_tasks_answerable', 'tasks', ['id'], unique=False, postgresql_where=sa.text('completed_at IS NULL AND pause_reason IS NULL'))
    op.create_index('ix_tasks_due_at_unreminded', 'tasks', ['due_at'], unique=False, postgresql_where=sa.text("completed_at IS NULL AND reminded_at IS NULL AND due_time IS NOT NULL AND delivery = 'now' AND assignee = 'user'"))
    op.create_index('ix_tasks_expires_at', 'tasks', ['expires_at'], unique=False, postgresql_where=sa.text("expires_at IS NOT NULL AND completed_at IS NULL AND NOT (flags && ARRAY['needs_reply', 'waiting_for_reply'])"))
    op.create_index('ix_tasks_activity_at_open', 'tasks', ['activity_at'], unique=False, postgresql_where=sa.text('completed_at IS NULL AND parent_id IS NULL AND system_key IS NULL AND external_ref_source IS NULL'))
    op.create_index('ix_tasks_parent_id', 'tasks', ['parent_id', 'user_id', 'parent_level'], unique=False, postgresql_where=sa.text('parent_id IS NOT NULL'))
    op.create_index('ix_tasks_reminded_at_ignored', 'tasks', ['reminded_at'], unique=False, postgresql_where=sa.text('is_reminder AND reminder_count = 1 AND completed_at IS NULL'))
    op.create_index('ix_tasks_seen_run_id_id_user_id', 'tasks', ['seen_run_id', 'id', 'user_id'], unique=False)
    op.create_index('ix_tasks_source_conversation_id_user_id', 'tasks', ['source_conversation_id', 'user_id'], unique=False)
    op.create_index('ix_tasks_template_id', 'tasks', ['template_id'], unique=False)
    op.create_index('ix_tasks_user_id_created_at', 'tasks', ['user_id', sa.literal_column('created_at DESC')], unique=False)
    op.create_index('ix_tasks_user_id_done', 'tasks', ['user_id', sa.literal_column('completed_at DESC')], unique=False, postgresql_where=sa.text('completed_at IS NOT NULL'))
    op.create_index('ix_tasks_user_id_open', 'tasks', ['user_id', 'assignee', sa.literal_column('created_at DESC')], unique=False, postgresql_where=sa.text('completed_at IS NULL'))
    op.create_index('uq_tasks_open_external_ref', 'tasks', ['user_id', 'external_ref_source', 'external_ref_id'], unique=True, postgresql_where=sa.text('external_ref_id IS NOT NULL AND completed_at IS NULL'))
    op.create_index('uq_tasks_system_key', 'tasks', ['user_id', 'system_key'], unique=True, postgresql_where=sa.text('system_key IS NOT NULL'))
    op.create_table('task_apps',
    sa.Column('task_id', sa.Text(), nullable=False),
    sa.Column('integration_id', sa.Text(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['integration_id'], ['integrations.integration_id'], name=op.f('task_apps_integration_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['task_id'], ['tasks.id'], name=op.f('task_apps_task_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('task_id', 'integration_id', name=op.f('task_apps_pkey')),
    comment='An app a task uses; whether it is connected is read from user_integrations.'
    )
    op.create_index('ix_task_apps_integration_id', 'task_apps', ['integration_id'], unique=False)
    op.create_table('task_asked_once',
    sa.Column('task_id', sa.Text(), nullable=False),
    sa.Column('question', sa.Text(), nullable=False),
    sa.Column('asked_on', sa.Date(), nullable=False),
    sa.CheckConstraint("question IN ('todos')", name=op.f('task_asked_once_question_check')),
    sa.ForeignKeyConstraint(['task_id'], ['tasks.id'], name=op.f('task_asked_once_task_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('task_id', 'question', name=op.f('task_asked_once_pkey')),
    comment='A question a task asks once ever, and the day it first asked it.'
    )
    op.create_table('task_checklist',
    sa.Column('task_id', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('completed', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("id <> ''", name=op.f('task_checklist_id_nonblank_check')),
    sa.ForeignKeyConstraint(['task_id'], ['tasks.id'], name=op.f('task_checklist_task_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('task_id', 'id', name=op.f('task_checklist_pkey')),
    sa.UniqueConstraint('task_id', 'position', deferrable=True, initially='DEFERRED', name=op.f('task_checklist_task_id_position_key')),
    comment="One line of a task's checklist, in the order the user keeps it."
    )
    op.create_table('task_documents',
    sa.Column('task_id', sa.Text(), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("body <> ''", name=op.f('task_documents_body_nonblank_check')),
    sa.CheckConstraint("kind IN ('activity', 'canvas', 'log', 'observations', 'sources')", name=op.f('task_documents_kind_check')),
    sa.ForeignKeyConstraint(['task_id'], ['tasks.id'], name=op.f('task_documents_task_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('task_id', 'kind', name=op.f('task_documents_pkey')),
    comment='A file GAIA keeps about a task, apart from the task so listing never loads it.'
    )
    op.create_table('task_links',
    sa.Column('task_id', sa.Text(), nullable=False),
    sa.Column('related_task_id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.CheckConstraint('task_id <> related_task_id', name=op.f('task_links_not_itself_check')),
    sa.ForeignKeyConstraint(['related_task_id', 'user_id'], ['tasks.id', 'tasks.user_id'], name=op.f('task_links_related_task_id_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['task_id', 'user_id'], ['tasks.id', 'tasks.user_id'], name=op.f('task_links_task_id_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('task_links_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('task_id', 'related_task_id', name=op.f('task_links_pkey')),
    comment='A task that builds on another one, in the order they were linked.'
    )
    op.create_index('ix_task_links_related_task_id_user_id', 'task_links', ['related_task_id', 'user_id'], unique=False)
    op.create_index('ix_task_links_task_id_user_id', 'task_links', ['task_id', 'user_id'], unique=False)
    op.create_index('ix_task_links_user_id', 'task_links', ['user_id'], unique=False)
    op.create_table('task_mail_cursors',
    sa.Column('task_id', sa.Text(), nullable=False),
    sa.Column('account', sa.Text(), nullable=False),
    sa.Column('processed_at', sa.BigInteger(), nullable=False),
    sa.CheckConstraint("account <> ''", name=op.f('task_mail_cursors_account_nonblank_check')),
    sa.ForeignKeyConstraint(['task_id'], ['tasks.id'], name=op.f('task_mail_cursors_task_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('task_id', 'account', name=op.f('task_mail_cursors_pkey')),
    comment='How far the Inbox desk has read one Gmail account: the last Unix second it dealt with.'
    )
    op.create_table('task_triggers',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('task_id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('set_by', sa.Text(), nullable=False),
    sa.Column('action', sa.Text(), server_default='execute', nullable=False),
    sa.Column('status', sa.Text(), server_default='active', nullable=False),
    sa.Column('run_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('cron', sa.Text(), nullable=True),
    sa.Column('every_weeks', sa.Integer(), server_default='1', nullable=False),
    sa.Column('weeks_from', sa.Date(), nullable=True, comment='The Monday of a week a cron counts; NULL when it counts every week'),
    sa.Column('timezone', sa.Text(), nullable=True, comment='The zone a cron reads its clock in; NULL follows the user as they travel'),
    sa.Column('next_fire_at', sa.DateTime(timezone=True), nullable=True, comment="The one time the scheduler scans: a clock's next time, or when the events waiting on it have paused long enough to run together"),
    sa.Column('needs_live', sa.Boolean(), sa.Computed('CASE WHEN next_fire_at IS NOT NULL THEN true END', persisted=True), nullable=True),
    sa.Column('trigger_name', sa.Text(), nullable=True),
    sa.Column('integration_id', sa.Text(), nullable=True, comment="The app the event comes from; NULL for an event of GAIA's own"),
    sa.Column('account_id', sa.Text(), nullable=True, comment='The one connected account whose events count; NULL counts every account'),
    sa.Column('config', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="The event's provider settings, shaped by trigger_name, read whole"),
    sa.Column('provider_trigger_ids', postgresql.ARRAY(sa.Text()), server_default='{}', nullable=False),
    sa.Column('resolution', sa.Text(), nullable=True),
    sa.Column('after_task_id', sa.Text(), nullable=True, comment="Fires each time this task finishes: when it is done, or a repeating one's run succeeds. NULL on a task trigger means the task it followed was deleted"),
    sa.Column('conditions', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False, comment='Field conditions checked in code before the gate, written whole'),
    sa.Column('match', sa.Text(), server_default='all', nullable=False),
    sa.Column('gate', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='Only if: the condition in words the model checks, written whole'),
    sa.Column('gate_skipped_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('cooldown_seconds', sa.Integer(), server_default='0', nullable=False),
    sa.Column('repeat_cooldown', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="Which payload fields name an event's subject and how long one subject holds off its repeats"),
    sa.Column('max_fires', sa.Integer(), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('fire_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('last_event_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(kind = 'at') = (run_at IS NOT NULL)", name=op.f('task_triggers_run_at_kind_check')),
    sa.CheckConstraint("(kind = 'event') = (trigger_name IS NOT NULL)", name=op.f('task_triggers_trigger_name_kind_check')),
    sa.CheckConstraint("(kind = 'schedule') = (cron IS NOT NULL)", name=op.f('task_triggers_cron_kind_check')),
    sa.CheckConstraint("action IN ('complete', 'execute', 'notify', 'unblock')", name=op.f('task_triggers_action_check')),
    sa.CheckConstraint("after_task_id IS NULL OR kind = 'task'", name=op.f('task_triggers_after_task_id_kind_check')),
    sa.CheckConstraint("id <> ''", name=op.f('task_triggers_id_nonblank_check')),
    sa.CheckConstraint("kind = 'event' OR (integration_id IS NULL AND config IS NULL AND resolution IS NULL AND provider_trigger_ids = '{}')", name=op.f('task_triggers_event_only_columns_check')),
    sa.CheckConstraint("kind IN ('at', 'event', 'schedule', 'task', 'watch', 'webhook')", name=op.f('task_triggers_kind_check')),
    sa.CheckConstraint("kind IN ('event', 'webhook') OR (gate IS NULL AND conditions = '[]'::jsonb AND repeat_cooldown IS NULL)", name=op.f('task_triggers_filters_need_a_payload_check')),
    sa.CheckConstraint("match IN ('all', 'any')", name=op.f('task_triggers_match_check')),
    sa.CheckConstraint("next_fire_at IS NULL OR status = 'active' OR kind IN ('event', 'task', 'webhook')", name=op.f('task_triggers_only_active_ones_are_due_check')),
    sa.CheckConstraint("resolution IN ('account', 'trigger_id')", name=op.f('task_triggers_resolution_check')),
    sa.CheckConstraint("set_by IN ('gaia', 'user')", name=op.f('task_triggers_set_by_check')),
    sa.CheckConstraint("status IN ('active', 'ended', 'paused')", name=op.f('task_triggers_status_check')),
    sa.CheckConstraint("trigger_name IN ('asana_task_trigger', 'calendar_event_created', 'calendar_event_starting_soon', 'github_commit_event', 'github_issue_added', 'github_pr_event', 'github_star_added', 'gmail_email_sent', 'gmail_new_message', 'gmail_poll_inbox', 'google_docs_document_deleted', 'google_docs_document_updated', 'google_docs_new_document', 'google_sheets_new_row', 'google_sheets_new_sheet', 'integration_connected', 'linear_comment_added', 'linear_issue_created', 'linear_issue_updated', 'notion_all_page_events', 'notion_new_page_in_db', 'notion_page_content_updated', 'notion_page_updated', 'sandbox_run', 'slack_channel_created', 'slack_new_message', 'todoist_new_task_created')", name=op.f('task_triggers_trigger_name_check')),
    sa.CheckConstraint('account_id IS NULL OR integration_id IS NOT NULL', name=op.f('task_triggers_account_names_its_app_check')),
    sa.CheckConstraint('after_task_id <> task_id', name=op.f('task_triggers_not_after_itself_check')),
    sa.CheckConstraint('fire_count >= 0 AND gate_skipped_count >= 0 AND cooldown_seconds >= 0 AND (max_fires IS NULL OR max_fires > 0)', name=op.f('task_triggers_counters_sane_check')),
    sa.CheckConstraint('timezone IS NULL OR cron IS NOT NULL', name=op.f('task_triggers_timezone_only_with_cron_check')),
    sa.CheckConstraint('every_weeks BETWEEN 1 AND 52 AND (every_weeks > 1) = (weeks_from IS NOT NULL) AND (weeks_from IS NULL OR cron IS NOT NULL)', name=op.f('task_triggers_weeks_check')),
    sa.ForeignKeyConstraint(['after_task_id', 'user_id'], ['tasks.id', 'tasks.user_id'], name=op.f('task_triggers_after_task_id_user_id_fkey'), ondelete='SET NULL (after_task_id)'),
    sa.ForeignKeyConstraint(['integration_id'], ['integrations.integration_id'], name=op.f('task_triggers_integration_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['task_id', 'user_id', 'needs_live'], ['tasks.id', 'tasks.user_id', 'tasks.is_live'], name='task_triggers_only_live_tasks_are_scheduled_fkey', ondelete='CASCADE', initially='DEFERRED', deferrable=True),
    sa.ForeignKeyConstraint(['task_id', 'user_id'], ['tasks.id', 'tasks.user_id'], name=op.f('task_triggers_task_id_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id', 'integration_id', 'account_id'], ['user_integration_accounts.user_id', 'user_integration_accounts.integration_id', 'user_integration_accounts.id'], name=op.f('task_triggers_user_id_integration_id_account_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('task_triggers_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('task_triggers_pkey')),
    sa.UniqueConstraint('id', 'kind', name=op.f('task_triggers_id_kind_key')),
    sa.UniqueConstraint('id', 'task_id', 'user_id', name=op.f('task_triggers_id_task_id_user_id_key')),
    sa.UniqueConstraint('id', 'user_id', name=op.f('task_triggers_id_user_id_key')),
    comment="One thing that starts or wakes a task: the user's When, or what GAIA is waiting for."
    )
    op.create_index('ix_task_triggers_after_task_id', 'task_triggers', ['after_task_id', 'user_id'], unique=False, postgresql_where=sa.text('after_task_id IS NOT NULL'))
    op.create_index('ix_task_triggers_expires_at', 'task_triggers', ['expires_at'], unique=False, postgresql_where=sa.text("expires_at IS NOT NULL AND status = 'active'"))
    op.create_index('ix_task_triggers_integration_id', 'task_triggers', ['integration_id'], unique=False)
    op.create_index('ix_task_triggers_next_fire_at', 'task_triggers', ['next_fire_at'], unique=False, postgresql_where=sa.text('next_fire_at IS NOT NULL'))
    op.create_index('ix_task_triggers_provider_trigger_ids', 'task_triggers', ['provider_trigger_ids'], unique=False, postgresql_using='gin')
    op.create_index('ix_task_triggers_task_id', 'task_triggers', ['task_id', 'user_id', 'needs_live'], unique=False)
    op.create_index('ix_task_triggers_user_id_account', 'task_triggers', ['user_id', 'integration_id', 'account_id'], unique=False)
    op.create_index('ix_task_triggers_user_id_trigger_name', 'task_triggers', ['user_id', 'trigger_name'], unique=False, postgresql_where=sa.text("trigger_name IS NOT NULL AND status = 'active'"))
    op.create_index('uq_task_triggers_one_gaia_check', 'task_triggers', ['task_id'], unique=True, postgresql_where=sa.text("kind = 'at' AND set_by = 'gaia' AND status = 'active'"))
    op.create_table('task_runs',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('task_id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('trigger_id', sa.Text(), nullable=True),
    sa.Column('cause', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), server_default='running', nullable=False),
    sa.Column('end_reason', sa.Text(), nullable=True),
    sa.Column('scheduled_for', sa.DateTime(timezone=True), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('lease_expires_at', sa.DateTime(timezone=True), nullable=True, comment='A live run keeps moving this on; past it the worker is dead and the run is closed'),
    sa.Column('duration_seconds', sa.Numeric(asdecimal=False), sa.Computed('extract(epoch FROM completed_at - started_at)', persisted=True), nullable=True),
    sa.Column('begun_at', sa.DateTime(timezone=True), nullable=True, comment='When a worker took it, which only one can; NULL on a run no worker ever reached'),
    sa.Column('attempt', sa.Integer(), server_default='1', nullable=False),
    sa.Column('retry_of_id', sa.Text(), nullable=True),
    sa.Column('retry_at', sa.DateTime(timezone=True), nullable=True, comment='When a failed run is tried again; cleared once anything else runs'),
    sa.Column('changed_something', sa.Boolean(), server_default='true', nullable=False, comment='Whether it sent or changed anything; assumed until the run proves it did not, since only a run that changed nothing is safe to try again'),
    sa.Column('summary', sa.Text(), nullable=True),
    sa.Column('told', sa.Text(), nullable=True, comment='What the user was told of it, as they read it; NULL when nothing was'),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('trace', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False, comment="The run's tool calls in order, written once at completion and read whole"),
    sa.Column('conversation_id', sa.Text(), nullable=True),
    sa.Column('run_mode', sa.Text(), server_default='agent', nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('playbook_id', sa.Text(), nullable=True),
    sa.Column('playbook_reason', sa.Text(), nullable=True, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.Column('delivery', sa.Text(), nullable=True),
    sa.Column('notification_id', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(status = 'running') = (completed_at IS NULL)", name=op.f('task_runs_running_until_completed_check')),
    sa.CheckConstraint("(status = 'running') = (lease_expires_at IS NOT NULL)", name=op.f('task_runs_only_live_runs_are_leased_check')),
    sa.CheckConstraint("(status = 'skipped') = (end_reason IS NOT NULL AND end_reason IN ('awaiting_answer', 'cost_budget', 'not_connected', 'onboarding_incomplete', 'overlapped', 'owner_dormant', 'owner_leaving', 'quota_exhausted', 'unpaid'))", name=op.f('task_runs_skip_reason_only_when_skipped_check')),
    sa.CheckConstraint("(status IN ('running', 'success')) = (end_reason IS NULL)", name=op.f('task_runs_end_reason_unless_running_or_success_check')),
    sa.CheckConstraint("end_reason IS NULL OR (status = 'stopped') = (end_reason = 'stopped_by_user')", name=op.f('task_runs_stopped_only_by_user_check')),
    sa.CheckConstraint("cause IN ('event', 'manual', 'resume', 'schedule', 'task', 'watch', 'webhook')", name=op.f('task_runs_cause_check')),
    sa.CheckConstraint("delivery IN ('brief', 'now', 'silent')", name=op.f('task_runs_delivery_check')),
    sa.CheckConstraint("end_reason IN ('agent_error', 'awaiting_answer', 'cost_budget', 'interrupted', 'not_connected', 'onboarding_incomplete', 'overlapped', 'owner_dormant', 'owner_leaving', 'playbook_fallback_failed', 'quota_exhausted', 'stopped_by_user', 'timed_out', 'unpaid')", name=op.f('task_runs_end_reason_check')),
    sa.CheckConstraint("playbook_reason IN ('heal', 'heal_attempts_exhausted', 'lookup_failed', 'no_playbook', 'replay_stopped', 'replay_suspect', 'several_events', 'stale_workflow_hash', 'stopped_by_user', 'wait_met', 'workflow_hash_match')", name=op.f('task_runs_playbook_reason_check')),
    sa.CheckConstraint("retry_at IS NULL OR (status = 'failed' AND NOT changed_something)", name=op.f('task_runs_only_a_harmless_failure_is_retried_check')),
    sa.CheckConstraint("run_mode IN ('agent', 'heal', 'replay', 'replay_fallback', 'system')", name=op.f('task_runs_run_mode_check')),
    sa.CheckConstraint("status IN ('failed', 'running', 'skipped', 'stopped', 'success')", name=op.f('task_runs_status_check')),
    sa.CheckConstraint('attempt > 0 AND (retry_of_id IS NULL OR attempt > 1)', name=op.f('task_runs_attempts_count_up_check')),
    sa.CheckConstraint('retry_of_id <> id', name=op.f('task_runs_not_a_retry_of_itself_check')),
    sa.ForeignKeyConstraint(['conversation_id', 'user_id'], ['conversations.conversation_id', 'conversations.user_id'], name=op.f('task_runs_conversation_id_user_id_fkey'), ondelete='SET NULL (conversation_id)'),
    sa.ForeignKeyConstraint(['notification_id', 'user_id'], ['notifications.notification_id', 'notifications.user_id'], name=op.f('task_runs_notification_id_user_id_fkey'), ondelete='SET NULL (notification_id)'),
    sa.ForeignKeyConstraint(['playbook_id', 'user_id'], ['playbooks.playbook_id', 'playbooks.user_id'], name=op.f('task_runs_playbook_id_user_id_fkey'), ondelete='SET NULL (playbook_id)'),
    sa.ForeignKeyConstraint(['retry_of_id', 'task_id', 'user_id'], ['task_runs.id', 'task_runs.task_id', 'task_runs.user_id'], name=op.f('task_runs_retry_of_id_task_id_user_id_fkey'), ondelete='SET NULL (retry_of_id)'),
    sa.ForeignKeyConstraint(['task_id', 'user_id'], ['tasks.id', 'tasks.user_id'], name=op.f('task_runs_task_id_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['trigger_id', 'task_id', 'user_id'], ['task_triggers.id', 'task_triggers.task_id', 'task_triggers.user_id'], name=op.f('task_runs_trigger_id_task_id_user_id_fkey'), ondelete='SET NULL (trigger_id)'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('task_runs_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('task_runs_pkey')),
    sa.UniqueConstraint('id', 'task_id', 'user_id', name=op.f('task_runs_id_task_id_user_id_key')),
    sa.UniqueConstraint('id', 'user_id', name=op.f('task_runs_id_user_id_key')),
    comment='One run of a GAIA task: what started it, what it did and how it ended.'
    )
    op.create_index('ix_task_runs_completed_at_traced', 'task_runs', ['completed_at'], unique=False, postgresql_where=sa.text("trace <> '[]'::jsonb"))
    op.create_index('ix_task_runs_conversation_id_user_id', 'task_runs', ['conversation_id', 'user_id'], unique=False)
    op.create_index('ix_task_runs_lease_expires_at', 'task_runs', ['lease_expires_at'], unique=False, postgresql_where=sa.text('lease_expires_at IS NOT NULL'))
    op.create_index('ix_task_runs_notification_id_user_id', 'task_runs', ['notification_id', 'user_id'], unique=False)
    op.create_index('ix_task_runs_playbook_id_user_id', 'task_runs', ['playbook_id', 'user_id'], unique=False)
    op.create_index('ix_task_runs_retry_at', 'task_runs', ['retry_at'], unique=False, postgresql_where=sa.text('retry_at IS NOT NULL'))
    op.create_index('ix_task_runs_retry_of_id_task_id_user_id', 'task_runs', ['retry_of_id', 'task_id', 'user_id'], unique=False)
    op.create_index('ix_task_runs_task_id_started_at', 'task_runs', ['task_id', 'user_id', sa.literal_column('started_at DESC')], unique=False)
    op.create_index('ix_task_runs_trigger_id_task_id_user_id', 'task_runs', ['trigger_id', 'task_id', 'user_id'], unique=False)
    op.create_index('ix_task_runs_user_id_started_at', 'task_runs', ['user_id', sa.literal_column('started_at DESC')], unique=False)
    op.create_index('uq_task_runs_one_live', 'task_runs', ['task_id'], unique=True, postgresql_where=sa.text("status = 'running'"))
    op.create_index('uq_task_runs_one_per_occurrence', 'task_runs', ['trigger_id', 'scheduled_for'], unique=True, postgresql_where=sa.text('trigger_id IS NOT NULL AND scheduled_for IS NOT NULL AND retry_of_id IS NULL'))
    op.create_index('uq_task_runs_one_retry', 'task_runs', ['task_id'], unique=True, postgresql_where=sa.text('retry_at IS NOT NULL'))
    op.create_table('task_trigger_holds',
    sa.Column('trigger_id', sa.Text(), nullable=False),
    sa.Column('subject', sa.Text(), nullable=False, comment="Digest of the subject's key fields"),
    sa.Column('claimed_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("subject <> ''", name=op.f('task_trigger_holds_subject_nonblank_check')),
    sa.ForeignKeyConstraint(['trigger_id'], ['task_triggers.id'], name=op.f('task_trigger_holds_trigger_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('trigger_id', 'subject', name=op.f('task_trigger_holds_pkey')),
    comment='When one subject last fired a trigger, so its repeats are held off for a while.'
    )
    op.create_table('task_trigger_skips',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('trigger_id', sa.Text(), nullable=False),
    sa.Column('event', sa.Text(), nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('certainty', sa.Float(), nullable=True),
    sa.CheckConstraint('certainty BETWEEN 0 AND 1', name=op.f('task_trigger_skips_certainty_is_a_probability_check')),
    sa.ForeignKeyConstraint(['trigger_id'], ['task_triggers.id'], name=op.f('task_trigger_skips_trigger_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('task_trigger_skips_pkey')),
    comment="An event a trigger's Only if turned away; only the newest few are kept."
    )
    op.create_index('ix_task_trigger_skips_trigger_id_id', 'task_trigger_skips', ['trigger_id', 'id'], unique=False)
    op.create_table('task_watches',
    sa.Column('trigger_id', sa.Text(), nullable=False),
    sa.Column('kind', sa.Text(), sa.Computed("'watch'", persisted=True), nullable=False),
    sa.Column('sentence', sa.Text(), nullable=False),
    sa.Column('template', sa.Text(), nullable=False),
    sa.Column('source', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='Where the value is read: an app, an API, a feed or a page'),
    sa.Column('condition', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='The change asked for, shaped by template, compared in code'),
    sa.Column('every_minutes', sa.Integer(), nullable=False),
    sa.Column('confirm_twice', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('last_value', sa.Text(), nullable=True),
    sa.Column('last_checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('unconfirmed_value', sa.Text(), nullable=True, comment='A change read once, waiting for a second read to agree before anyone is told'),
    sa.Column('unconfirmed_since', sa.DateTime(timezone=True), nullable=True),
    sa.Column('blind_reason', sa.Text(), nullable=True),
    sa.Column('blind_since', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("blind_reason IN ('blocked', 'page_changed', 'signed_out', 'unreachable')", name=op.f('task_watches_blind_reason_check')),
    sa.CheckConstraint("kind IN ('watch')", name=op.f('task_watches_kind_check')),
    sa.CheckConstraint("sentence <> ''", name=op.f('task_watches_sentence_nonblank_check')),
    sa.CheckConstraint("template IN ('new_items', 'open', 'reply_by', 'state', 'threshold', 'uptime')", name=op.f('task_watches_template_check')),
    sa.CheckConstraint('(blind_reason IS NULL) = (blind_since IS NULL)', name=op.f('task_watches_blind_reason_has_its_time_check')),
    sa.CheckConstraint('(unconfirmed_value IS NULL) = (unconfirmed_since IS NULL)', name=op.f('task_watches_unconfirmed_value_has_its_time_check')),
    sa.CheckConstraint('every_minutes > 0', name=op.f('task_watches_every_minutes_positive_check')),
    sa.ForeignKeyConstraint(['trigger_id', 'kind'], ['task_triggers.id', 'task_triggers.kind'], name=op.f('task_watches_trigger_id_kind_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('trigger_id', name=op.f('task_watches_pkey')),
    comment='What a watch trigger reads, how it decides, and the last thing it saw.'
    )
    op.create_index('ix_task_watches_trigger_id_kind', 'task_watches', ['trigger_id', 'kind'], unique=False)
    op.create_table('task_webhooks',
    sa.Column('trigger_id', sa.Text(), nullable=False),
    sa.Column('kind', sa.Text(), sa.Computed("'webhook'", persisted=True), nullable=False),
    sa.Column('path_token', sa.Text(), nullable=False, comment="This row's own handle; it references nothing"),
    sa.Column('signing', sa.Text(), server_default='none', nullable=False),
    sa.Column('secret_encrypted', sa.Text(), nullable=True),
    sa.Column('last_received_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("kind IN ('webhook')", name=op.f('task_webhooks_kind_check')),
    sa.CheckConstraint("signing <> 'none' OR secret_encrypted IS NULL", name=op.f('task_webhooks_secret_only_when_signed_check')),
    sa.CheckConstraint("signing IN ('github', 'none', 'secret', 'stripe')", name=op.f('task_webhooks_signing_check')),
    sa.CheckConstraint('char_length(path_token) >= 24', name=op.f('task_webhooks_path_token_unguessable_check')),
    sa.ForeignKeyConstraint(['trigger_id', 'kind'], ['task_triggers.id', 'task_triggers.kind'], name=op.f('task_webhooks_trigger_id_kind_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('trigger_id', name=op.f('task_webhooks_pkey')),
    sa.UniqueConstraint('path_token', name=op.f('task_webhooks_path_token_key')),
    comment='The URL a webhook trigger listens on and how its requests are checked.'
    )
    op.create_index('ix_task_webhooks_trigger_id_kind', 'task_webhooks', ['trigger_id', 'kind'], unique=False)
    op.create_table('task_events',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('trigger_id', sa.Text(), nullable=True),
    sa.Column('task_id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('event_key', sa.Text(), nullable=False, comment="The provider's own id for it: the same event sent twice is one"),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='What the provider sent, shaped by the trigger, dropped once handled'),
    sa.Column('received_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('ready_at', sa.DateTime(timezone=True), nullable=True, comment="When its own run may start: an answer's, or a change a watch saw. An app's event follows its trigger's time instead"),
    sa.Column('interrupts_because', sa.Text(), nullable=True, comment="Why it may break into the user's quiet hours; NULL when it does not"),
    sa.Column('tries', sa.Integer(), server_default='0', nullable=False, comment='Runs that took it and really started'),
    sa.Column('run_id', sa.Text(), nullable=True),
    sa.Column('handled_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("event_key <> ''", name=op.f('task_events_event_key_nonblank_check')),
    sa.CheckConstraint("id <> ''", name=op.f('task_events_id_nonblank_check')),
    sa.CheckConstraint('(handled_at IS NULL) = (payload IS NOT NULL)', name=op.f('task_events_payload_until_handled_check')),
    sa.CheckConstraint('trigger_id IS NOT NULL OR ready_at IS NOT NULL', name=op.f('task_events_an_answer_has_its_own_time_check')),
    sa.ForeignKeyConstraint(['run_id', 'task_id', 'user_id'], ['task_runs.id', 'task_runs.task_id', 'task_runs.user_id'], name=op.f('task_events_run_id_task_id_user_id_fkey'), ondelete='SET NULL (run_id)'),
    sa.ForeignKeyConstraint(['task_id', 'user_id'], ['tasks.id', 'tasks.user_id'], name=op.f('task_events_task_id_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['trigger_id', 'task_id', 'user_id'], ['task_triggers.id', 'task_triggers.task_id', 'task_triggers.user_id'], name=op.f('task_events_trigger_id_task_id_user_id_fkey'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('task_events_user_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('task_events_pkey')),
    sa.UniqueConstraint('trigger_id', 'event_key', name=op.f('task_events_trigger_id_event_key_key')),
    comment="An event that reached a trigger, or the user's answer to the task, kept until a run has dealt with it.\n\nAn answer (a reply, an approval, an app just connected) belongs to no trigger.\n\nA run that fails gives its events back, so the next run takes them. Once dealt with, only the\nkey stays, to turn a repeat delivery away; what the event said is gone."
    )
    op.create_index('ix_task_events_handled_at', 'task_events', ['handled_at'], unique=False, postgresql_where=sa.text('handled_at IS NOT NULL'))
    op.create_index('ix_task_events_ready_at', 'task_events', ['ready_at'], unique=False, postgresql_where=sa.text('ready_at IS NOT NULL AND handled_at IS NULL AND run_id IS NULL'))
    op.create_index('ix_task_events_run_id_task_id_user_id', 'task_events', ['run_id', 'task_id', 'user_id'], unique=False)
    op.create_index('ix_task_events_task_id_user_id', 'task_events', ['task_id', 'user_id'], unique=False)
    op.create_index('ix_task_events_trigger_id_task_id_user_id', 'task_events', ['trigger_id', 'task_id', 'user_id'], unique=False)
    op.create_index('ix_task_events_user_id', 'task_events', ['user_id'], unique=False)
    op.create_index('ix_task_events_waiting', 'task_events', ['task_id', 'received_at'], unique=False, postgresql_where=sa.text('handled_at IS NULL'))
    op.create_index('uq_task_events_answer', 'task_events', ['task_id', 'event_key'], unique=True, postgresql_where=sa.text('trigger_id IS NULL'))
    op.create_table('task_watch_items',
    sa.Column('trigger_id', sa.Text(), nullable=False),
    sa.Column('item_key', sa.Text(), nullable=False),
    sa.Column('seen_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("item_key <> ''", name=op.f('task_watch_items_item_key_nonblank_check')),
    sa.ForeignKeyConstraint(['trigger_id'], ['task_watches.trigger_id'], name=op.f('task_watch_items_trigger_id_fkey'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('trigger_id', 'item_key', name=op.f('task_watch_items_pkey')),
    comment='Something a watch has already told the user about, so it never tells them twice.'
    )
    op.create_index('ix_task_watch_items_seen_at', 'task_watch_items', ['seen_at'], unique=False)
    op.add_column('conversations', sa.Column('task_id', sa.Text(), nullable=True, comment='The task whose runs happen here; a task has one such chat'))
    op.create_index('uq_conversations_task_id', 'conversations', ['task_id', 'user_id'], unique=True, postgresql_where=sa.text('task_id IS NOT NULL'))
    op.create_foreign_key(op.f('conversations_task_id_user_id_fkey'), 'conversations', 'tasks', ['task_id', 'user_id'], ['id', 'user_id'], ondelete='SET NULL (task_id)', use_alter=True)
    op.add_column('notifications', sa.Column('request_task_id', sa.Text(), nullable=True))
    op.create_index('ix_notifications_request_task_id_user_id', 'notifications', ['request_task_id', 'user_id'], unique=False, postgresql_where=sa.text('request_task_id IS NOT NULL'))
    op.create_foreign_key(op.f('notifications_request_task_id_user_id_fkey'), 'notifications', 'tasks', ['request_task_id', 'user_id'], ['id', 'user_id'], ondelete='SET NULL (request_task_id)')
    op.add_column('pending_brief_items', sa.Column('task_id', sa.Text(), nullable=True))
    op.create_index('ix_pending_brief_items_task_id_user_id', 'pending_brief_items', ['task_id', 'user_id'], unique=False, postgresql_where=sa.text('task_id IS NOT NULL'))
    op.create_foreign_key(op.f('pending_brief_items_task_id_user_id_fkey'), 'pending_brief_items', 'tasks', ['task_id', 'user_id'], ['id', 'user_id'], ondelete='SET NULL (task_id)')
    op.add_column('waits', sa.Column('waiter_task_id', sa.Text(), nullable=True))
    _breaking("ban-drop-constraint", "ALTER TABLE waits DROP CONSTRAINT waits_key")
    op.create_unique_constraint('waits_key', 'waits', ['user_id', 'condition', 'subject_integration_id', 'subject_workflow_id', 'subject_conversation_id', 'waiter', 'waiter_conversation_id', 'waiter_todo_id', 'waiter_workflow_id', 'waiter_task_id'], postgresql_nulls_not_distinct=True)
    op.create_index('ix_waits_user_id_waiter_task_id', 'waits', ['user_id', 'waiter_task_id'], unique=False, postgresql_where=sa.text('waiter_task_id IS NOT NULL'))
    op.create_foreign_key(op.f('waits_waiter_task_id_user_id_fkey'), 'waits', 'tasks', ['waiter_task_id', 'user_id'], ['id', 'user_id'], ondelete='CASCADE')
    # Tasks and their runs point at each other, so this key waits for both tables.
    op.execute(
        "ALTER TABLE tasks ADD CONSTRAINT tasks_seen_run_id_id_user_id_fkey"
        " FOREIGN KEY (seen_run_id, id, user_id) REFERENCES task_runs (id, task_id, user_id)"
        " ON DELETE SET NULL (seen_run_id)"
    )
    for table in _TOUCHED:
        op.execute(touch_trigger(table))
    _admit("outbox", "effect", (*_EFFECTS, "task_asks", "task_held_results", "task_listener", "task_offer", "task_reminder", "task_run", "tell"))
    _admit("pending_brief_items", "source", (*_BRIEF_SOURCES, "task"))
    _admit("workflow_executions", "playbook_reason", (*_PLAYBOOK_REASONS, "several_events"))
    _admit("waits", "waiter", (*_WAITERS, "task"))
    _admit("approval_ledger", "owner_run_type", (*_OWNERS, "task"))
    _shape_waiter((*_WAITERS, "task"))


def downgrade() -> None:
    op.execute("DELETE FROM outbox WHERE effect IN ('task_asks', 'task_held_results', 'task_listener', 'task_offer', 'task_reminder', 'task_run', 'tell')")
    op.execute("DELETE FROM pending_brief_items WHERE source = 'task'")
    _admit("outbox", "effect", _EFFECTS)
    _admit("pending_brief_items", "source", _BRIEF_SOURCES)
    _admit("workflow_executions", "playbook_reason", _PLAYBOOK_REASONS)
    _admit("waits", "waiter", _WAITERS)
    _admit("approval_ledger", "owner_run_type", _OWNERS)
    _shape_waiter(_WAITERS)
    op.drop_constraint("tasks_seen_run_id_id_user_id_fkey", "tasks", type_="foreignkey")
    op.drop_constraint(op.f('waits_waiter_task_id_user_id_fkey'), 'waits', type_='foreignkey')
    op.drop_index('ix_waits_user_id_waiter_task_id', table_name='waits', postgresql_where=sa.text('waiter_task_id IS NOT NULL'))
    op.drop_constraint('waits_key', 'waits', type_='unique')
    op.create_unique_constraint(op.f('waits_key'), 'waits', ['user_id', 'condition', 'subject_integration_id', 'subject_workflow_id', 'subject_conversation_id', 'waiter', 'waiter_conversation_id', 'waiter_todo_id', 'waiter_workflow_id'], postgresql_nulls_not_distinct=True)
    op.drop_column('waits', 'waiter_task_id')
    op.drop_constraint(op.f('pending_brief_items_task_id_user_id_fkey'), 'pending_brief_items', type_='foreignkey')
    op.drop_index('ix_pending_brief_items_task_id_user_id', table_name='pending_brief_items', postgresql_where=sa.text('task_id IS NOT NULL'))
    op.drop_column('pending_brief_items', 'task_id')
    op.drop_constraint(op.f('notifications_request_task_id_user_id_fkey'), 'notifications', type_='foreignkey')
    op.drop_index('ix_notifications_request_task_id_user_id', table_name='notifications', postgresql_where=sa.text('request_task_id IS NOT NULL'))
    op.drop_column('notifications', 'request_task_id')
    op.drop_constraint(op.f('conversations_task_id_user_id_fkey'), 'conversations', type_='foreignkey')
    op.drop_index('uq_conversations_task_id', table_name='conversations', postgresql_where=sa.text('task_id IS NOT NULL'))
    op.drop_column('conversations', 'task_id')
    op.drop_index('ix_task_watch_items_seen_at', table_name='task_watch_items')
    op.drop_table('task_watch_items')
    op.drop_index('uq_task_events_answer', table_name='task_events', postgresql_where=sa.text('trigger_id IS NULL'))
    op.drop_index('ix_task_events_waiting', table_name='task_events', postgresql_where=sa.text('handled_at IS NULL'))
    op.drop_index('ix_task_events_user_id', table_name='task_events')
    op.drop_index('ix_task_events_trigger_id_task_id_user_id', table_name='task_events')
    op.drop_index('ix_task_events_task_id_user_id', table_name='task_events')
    op.drop_index('ix_task_events_run_id_task_id_user_id', table_name='task_events')
    op.drop_index('ix_task_events_ready_at', table_name='task_events', postgresql_where=sa.text('ready_at IS NOT NULL AND handled_at IS NULL AND run_id IS NULL'))
    op.drop_index('ix_task_events_handled_at', table_name='task_events', postgresql_where=sa.text('handled_at IS NOT NULL'))
    op.drop_table('task_events')
    op.drop_index('ix_task_webhooks_trigger_id_kind', table_name='task_webhooks')
    op.drop_table('task_webhooks')
    op.drop_index('ix_task_watches_trigger_id_kind', table_name='task_watches')
    op.drop_table('task_watches')
    op.drop_index('ix_task_trigger_skips_trigger_id_id', table_name='task_trigger_skips')
    op.drop_table('task_trigger_skips')
    op.drop_table('task_trigger_holds')
    op.drop_index('uq_task_runs_one_retry', table_name='task_runs', postgresql_where=sa.text('retry_at IS NOT NULL'))
    op.drop_index('uq_task_runs_one_per_occurrence', table_name='task_runs', postgresql_where=sa.text('trigger_id IS NOT NULL AND scheduled_for IS NOT NULL AND retry_of_id IS NULL'))
    op.drop_index('uq_task_runs_one_live', table_name='task_runs', postgresql_where=sa.text("status = 'running'"))
    op.drop_index('ix_task_runs_user_id_started_at', table_name='task_runs')
    op.drop_index('ix_task_runs_trigger_id_task_id_user_id', table_name='task_runs')
    op.drop_index('ix_task_runs_task_id_started_at', table_name='task_runs')
    op.drop_index('ix_task_runs_retry_of_id_task_id_user_id', table_name='task_runs')
    op.drop_index('ix_task_runs_retry_at', table_name='task_runs', postgresql_where=sa.text('retry_at IS NOT NULL'))
    op.drop_index('ix_task_runs_playbook_id_user_id', table_name='task_runs')
    op.drop_index('ix_task_runs_notification_id_user_id', table_name='task_runs')
    op.drop_index('ix_task_runs_lease_expires_at', table_name='task_runs', postgresql_where=sa.text('lease_expires_at IS NOT NULL'))
    op.drop_index('ix_task_runs_conversation_id_user_id', table_name='task_runs')
    op.drop_index('ix_task_runs_completed_at_traced', table_name='task_runs', postgresql_where=sa.text("trace <> '[]'::jsonb"))
    op.drop_table('task_runs')
    op.drop_index('uq_task_triggers_one_gaia_check', table_name='task_triggers', postgresql_where=sa.text("kind = 'at' AND set_by = 'gaia' AND status = 'active'"))
    op.drop_index('ix_task_triggers_user_id_trigger_name', table_name='task_triggers', postgresql_where=sa.text("trigger_name IS NOT NULL AND status = 'active'"))
    op.drop_index('ix_task_triggers_user_id_account', table_name='task_triggers')
    op.drop_index('ix_task_triggers_task_id', table_name='task_triggers')
    op.drop_index('ix_task_triggers_provider_trigger_ids', table_name='task_triggers', postgresql_using='gin')
    op.drop_index('ix_task_triggers_next_fire_at', table_name='task_triggers', postgresql_where=sa.text('next_fire_at IS NOT NULL'))
    op.drop_index('ix_task_triggers_integration_id', table_name='task_triggers')
    op.drop_index('ix_task_triggers_expires_at', table_name='task_triggers', postgresql_where=sa.text("expires_at IS NOT NULL AND status = 'active'"))
    op.drop_index('ix_task_triggers_after_task_id', table_name='task_triggers', postgresql_where=sa.text('after_task_id IS NOT NULL'))
    op.drop_table('task_triggers')
    op.drop_table('task_mail_cursors')
    op.drop_index('ix_task_links_user_id', table_name='task_links')
    op.drop_index('ix_task_links_task_id_user_id', table_name='task_links')
    op.drop_index('ix_task_links_related_task_id_user_id', table_name='task_links')
    op.drop_table('task_links')
    op.drop_table('task_documents')
    op.drop_table('task_checklist')
    op.drop_table('task_asked_once')
    op.drop_index('ix_task_apps_integration_id', table_name='task_apps')
    op.drop_table('task_apps')
    op.drop_index('uq_tasks_system_key', table_name='tasks', postgresql_where=sa.text('system_key IS NOT NULL'))
    op.drop_index('uq_tasks_open_external_ref', table_name='tasks', postgresql_where=sa.text('external_ref_id IS NOT NULL AND completed_at IS NULL'))
    op.drop_index('ix_tasks_user_id_open', table_name='tasks', postgresql_where=sa.text('completed_at IS NULL'))
    op.drop_index('ix_tasks_user_id_done', table_name='tasks', postgresql_where=sa.text('completed_at IS NOT NULL'))
    op.drop_index('ix_tasks_user_id_created_at', table_name='tasks')
    op.drop_index('ix_tasks_template_id', table_name='tasks')
    op.drop_index('ix_tasks_source_conversation_id_user_id', table_name='tasks')
    op.drop_index('ix_tasks_seen_run_id_id_user_id', table_name='tasks')
    op.drop_index('ix_tasks_reminded_at_ignored', table_name='tasks', postgresql_where=sa.text('is_reminder AND reminder_count = 1 AND completed_at IS NULL'))
    op.drop_index('ix_tasks_parent_id', table_name='tasks', postgresql_where=sa.text('parent_id IS NOT NULL'))
    op.drop_index('ix_tasks_expires_at', table_name='tasks', postgresql_where=sa.text("expires_at IS NOT NULL AND completed_at IS NULL AND NOT (flags && ARRAY['needs_reply', 'waiting_for_reply'])"))
    op.drop_index('ix_tasks_due_at_unreminded', table_name='tasks', postgresql_where=sa.text("completed_at IS NULL AND reminded_at IS NULL AND due_time IS NOT NULL AND delivery = 'now' AND assignee = 'user'"))
    op.drop_index('ix_tasks_activity_at_open', table_name='tasks', postgresql_where=sa.text('completed_at IS NULL AND parent_id IS NULL AND system_key IS NULL AND external_ref_source IS NULL'))
    op.drop_index('ix_tasks_answerable', table_name='tasks', postgresql_where=sa.text('completed_at IS NULL AND pause_reason IS NULL'))
    op.drop_table('tasks')
    op.drop_index('ix_task_template_apps_integration_id', table_name='task_template_apps')
    op.drop_table('task_template_apps')
    op.drop_index('ix_task_templates_user_id', table_name='task_templates')
    op.drop_index('ix_task_templates_is_featured_published_at', table_name='task_templates')
    op.drop_table('task_templates')
