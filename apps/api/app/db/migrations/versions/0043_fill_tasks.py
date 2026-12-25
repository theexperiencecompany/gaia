"""Move every todo, workflow and reminder into tasks, each keeping its id.

One statement per table, in one transaction: either all of it is there or none of it is. The last
statement counts what should have moved and raises if anything is missing, so a wrong move rolls
back instead of shipping. Not carried over, by decision: projects, user labels, generated steps,
cancelled reminders, and the "Generate workflow" copies of todos that never ran. The ones that did
run become subtasks of their todo.

Nothing here can ping anyone: migrated to-dos are told in the brief as they are today, and no
task carries a run the user has not been told about.

Revision ID: 0043_fill_tasks
Revises: 0042_tasks
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0043_fill_tasks"
down_revision: str | Sequence[str] | None = "0042_tasks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The zone each user's clock is in; one Postgres does not know would fail every date it touches.
_ZONES = """
CREATE TEMP TABLE zone_of AS
SELECT u.id AS user_id, coalesce(z.name, 'UTC') AS zone
FROM users u LEFT JOIN pg_timezone_names z ON z.name = u.timezone
"""

#: The app each event comes from, limited to apps this install still has.
_APPS = """
CREATE TEMP TABLE app_of_trigger AS
SELECT named.trigger_name, i.integration_id
FROM (VALUES
    ('asana_task_trigger', 'asana'),
    ('calendar_event_created', 'googlecalendar'),
    ('calendar_event_starting_soon', 'googlecalendar'),
    ('github_commit_event', 'github'),
    ('github_issue_added', 'github'),
    ('github_pr_event', 'github'),
    ('github_star_added', 'github'),
    ('gmail_email_sent', 'gmail'),
    ('gmail_new_message', 'gmail'),
    ('gmail_poll_inbox', 'gmail'),
    ('google_docs_document_deleted', 'googledocs'),
    ('google_docs_document_updated', 'googledocs'),
    ('google_docs_new_document', 'googledocs'),
    ('google_sheets_new_row', 'googlesheets'),
    ('google_sheets_new_sheet', 'googlesheets'),
    ('linear_comment_added', 'linear'),
    ('linear_issue_created', 'linear'),
    ('linear_issue_updated', 'linear'),
    ('notion_all_page_events', 'notion'),
    ('notion_new_page_in_db', 'notion'),
    ('notion_page_content_updated', 'notion'),
    ('notion_page_updated', 'notion'),
    ('slack_channel_created', 'slack'),
    ('slack_new_message', 'slack'),
    ('todoist_new_task_created', 'todoist')
) AS named (trigger_name, integration_id)
JOIN integrations i ON i.integration_id = named.integration_id
"""

#: Each todo's due moment as the date and clock time its user meant. Midnight and 23:59 are how
#: the app stored "that day"; a zoneless UTC midnight is a bare date, whatever zone the user is in.
_DUES = """
CREATE TEMP TABLE due_of AS
SELECT id, local::date AS due_on, zone,
       CASE WHEN local::time = '00:00' OR local::time >= '23:59' THEN NULL
            ELSE date_trunc('minute', local)::time END AS due_time
FROM (
    SELECT t.id, coalesce(own.name, z.zone) AS zone,
           CASE WHEN t.due_date_timezone IS NULL AND (t.due_date AT TIME ZONE 'UTC')::time = '00:00'
                THEN t.due_date AT TIME ZONE 'UTC'
                ELSE t.due_date AT TIME ZONE coalesce(own.name, z.zone) END AS local
    FROM todos t
    JOIN zone_of z ON z.user_id = t.user_id
    LEFT JOIN pg_timezone_names own ON own.name = t.due_date_timezone
    WHERE t.due_date IS NOT NULL
) d
"""

_TODOS = """
INSERT INTO tasks (
    id, user_id, assignee, title, body, priority, parent_id, due_on, due_time, due_timezone,
    completed_at, completed_by, paused_at, pause_reason, waiting_on, expires_at,
    delivery, reads_only_from_apps, flags, source_conversation_id, worded_through_seq,
    external_ref_source, external_ref_id, external_ref_account, created_at, updated_at, activity_at
)
SELECT t.id, t.user_id,
       CASE WHEN g.is_gaia THEN 'gaia' ELSE 'user' END,
       left(t.title, 200),
       CASE WHEN char_length(t.title) > 200 THEN concat_ws(E'\\n\\n', t.title, t.description)
            ELSE t.description END,
       t.priority, t.parent_todo_id, d.due_on, d.due_time, d.zone,
       -- One reopened after it was done still names who had finished it.
       t.completed_at, CASE WHEN t.completed THEN t.completed_by END,
       CASE WHEN t.pause_reason IS NOT NULL THEN coalesce(t.paused_at, t.updated_at) END,
       t.pause_reason,
       CASE WHEN g.is_gaia THEN t.waiting_on END,
       t.expires_at,
       CASE WHEN g.is_gaia THEN t.delivery ELSE 'brief' END,
       g.is_gaia AND t.reads_only_from_apps,
       array_remove(ARRAY[
           CASE WHEN 'action-needed' = ANY (t.labels) THEN 'action_needed' END,
           CASE WHEN 'needs-reply' = ANY (t.labels) THEN 'needs_reply' END,
           CASE WHEN 'waiting-for-reply' = ANY (t.labels) THEN 'waiting_for_reply' END
       ], NULL),
       -- Nobody kept who worded an older todo: nothing of one that names no place counts.
       t.source_conversation_id, coalesce(t.worded_through_seq, 0),
       t.external_ref_source, t.external_ref_id, t.external_ref_account,
       t.created_at, t.updated_at, t.activity_at
FROM todos t
CROSS JOIN LATERAL (SELECT 'gaia-tracked' = ANY (t.labels) AS is_gaia) g
LEFT JOIN due_of d ON d.id = t.id
"""

#: Which workflows become tasks. A copy made from a todo moves only if it ever ran, under that
#: todo (or its parent, since a subtask holds none). A template is not anyone's task.
_KEPT = """
CREATE TEMP TABLE kept_workflow AS
SELECT w.id, coalesce(t.parent_todo_id, t.id) AS parent_id, t.completed_at,
       CASE WHEN t.completed THEN t.completed_by END AS completed_by
FROM workflows w
LEFT JOIN todos t ON t.id = w.source_todo_id AND t.user_id = w.user_id
WHERE w.user_id IS NOT NULL AND NOT w.is_explore
  AND (w.source_todo_id IS NULL
       OR EXISTS (SELECT 1 FROM workflow_executions e WHERE e.workflow_id = w.id))
"""

_WORKFLOWS = """
INSERT INTO tasks (
    id, user_id, assignee, title, body, parent_id, completed_at, completed_by, paused_at,
    pause_reason, delivery, delivery_channel, icon, icon_color, origin, system_key,
    source_conversation_id, worded_through_seq, title_they_wrote, created_at, updated_at, activity_at
)
SELECT w.id, w.user_id, 'gaia',
       left(w.title, 200),
       CASE WHEN char_length(w.title) > 200 THEN concat_ws(E'\\n\\n', w.title, nullif(w.prompt, ''))
            ELSE nullif(coalesce(nullif(w.prompt, ''), w.description), '') END,
       k.parent_id, k.completed_at, k.completed_by,
       CASE WHEN NOT w.activated THEN coalesce(w.deactivated_at, w.updated_at) END,
       CASE WHEN NOT w.activated THEN w.deactivated_reason END,
       w.delivery, w.delivery_channel,
       w.icon,
       CASE WHEN lower(w.icon_color) ~ '^#[0-9a-f]{6}$' THEN lower(w.icon_color) END,
       CASE w.created_via WHEN 'user_created' THEN 'app' WHEN 'todo_requested' THEN 'app'
            WHEN 'chat_agent' THEN 'chat' WHEN 'todo_converted' THEN 'chat'
            WHEN 'system' THEN 'system' END,
       w.system_workflow_key, w.source_conversation_id,
       -- One GAIA only renamed still says, in its description, what they asked for.
       CASE WHEN w.titled_by_gaia THEN coalesce(w.worded_through_seq, 0) ELSE w.worded_through_seq END,
       CASE WHEN w.titled_by_gaia AND w.worded_through_seq IS NULL
            THEN nullif(btrim(w.description), '') END,
       w.created_at, w.updated_at, w.updated_at
FROM workflows w JOIN kept_workflow k ON k.id = w.id
"""

_REMINDERS = """
INSERT INTO tasks (
    id, user_id, assignee, title, body, is_reminder, due_on, due_time, due_timezone, reminded_at,
    completed_at, paused_at, pause_reason, delivery, source_conversation_id,
    created_at, updated_at, activity_at
)
SELECT r.id, r.user_id, 'user', left(said.title, 200),
       CASE WHEN char_length(said.title) > 200 THEN concat_ws(E'\\n\\n', said.title, said.body)
            ELSE said.body END,
       true,
       CASE WHEN once.due THEN local.at::date END,
       CASE WHEN once.due THEN date_trunc('minute', local.at)::time END,
       CASE WHEN once.due THEN local.zone END,
       CASE WHEN r.status = 'completed' THEN coalesce(r.scheduled_at, r.updated_at) END,
       CASE WHEN r.status = 'completed' THEN coalesce(r.scheduled_at, r.updated_at) END,
       CASE WHEN r.status = 'paused' THEN coalesce(r.paused_at, r.updated_at) END,
       CASE WHEN r.status = 'paused' THEN r.pause_reason END,
       'now', r.source_conversation_id, r.created_at, r.updated_at, r.updated_at
FROM reminders r
JOIN zone_of z ON z.user_id = r.user_id
LEFT JOIN pg_timezone_names own ON own.name = r.timezone
CROSS JOIN LATERAL (
    SELECT coalesce(own.name, z.zone) AS zone,
           r.scheduled_at AT TIME ZONE coalesce(own.name, z.zone) AS at
) local
CROSS JOIN LATERAL (SELECT r.repeat IS NULL AND r.scheduled_at IS NOT NULL AS due) once
CROSS JOIN LATERAL (
    SELECT coalesce(nullif(btrim(r.title), ''), nullif(btrim(r.body), ''), 'Reminder') AS title,
           CASE WHEN nullif(btrim(r.title), '') IS NOT NULL THEN nullif(btrim(r.body), '') END AS body
) said
WHERE r.status <> 'cancelled'
"""

#: A row's own trigger id: the same every time, so a rehearsal can be compared with the real move.
_TRIGGER_ID = "'trg_' || left(md5({key}), 24)"

#: A GAIA todo's next run. A repeat is the user's When, whatever set it; a single time is GAIA's own
#: check while it waits, else the start the user asked for. The old shortcuts become the cron they meant.
_TODO_CLOCKS = f"""
INSERT INTO task_triggers (id, task_id, user_id, kind, set_by, run_at, cron, next_fire_at, created_at, updated_at)
SELECT {_TRIGGER_ID.format(key="t.id || '/clock'")}, t.id, t.user_id,
       CASE WHEN c.cron IS NULL THEN 'at' ELSE 'schedule' END,
       CASE WHEN c.cron IS NULL AND t.waiting_on IS NOT NULL THEN 'gaia' ELSE 'user' END,
       CASE WHEN c.cron IS NULL THEN t.scheduled_at END, c.cron,
       CASE WHEN t.pause_reason IS NULL THEN t.scheduled_at END, t.created_at, t.updated_at
FROM todos t
JOIN zone_of z ON z.user_id = t.user_id
CROSS JOIN LATERAL (
    SELECT coalesce(t.scheduled_at, t.created_at) AT TIME ZONE z.zone AS at
) anchor
CROSS JOIN LATERAL (
    SELECT extract(minute FROM anchor.at)::int AS m, extract(hour FROM anchor.at)::int AS h,
           extract(dow FROM anchor.at)::int AS dow
) clock
CROSS JOIN LATERAL (
    SELECT CASE t.recurrence
        WHEN 'daily' THEN format('%s %s * * *', clock.m, clock.h)
        WHEN 'weekly' THEN format('%s %s * * %s', clock.m, clock.h, clock.dow)
        WHEN 'every_4h' THEN format('%s %s-23/4 * * *', clock.m, clock.h % 4)
        WHEN 'every_1h' THEN format('%s * * * *', clock.m)
        ELSE CASE WHEN 'gaia-tracked' = ANY (t.labels) THEN t.recurrence END
    END AS cron
) c
WHERE NOT t.completed AND (t.scheduled_at IS NOT NULL OR c.cron IS NOT NULL)
"""

_TODO_EVENTS = """
INSERT INTO task_triggers (
    id, task_id, user_id, kind, set_by, action, status, trigger_name, integration_id,
    account_id, config, provider_trigger_ids, resolution, conditions, match, gate, gate_skipped_count, cooldown_seconds,
    repeat_cooldown, max_fires, expires_at, fire_count, last_event_at, created_at, updated_at
)
SELECT s.id, s.todo_id, t.user_id, 'event', 'gaia', s.action, s.status, s.trigger_name,
       app.integration_id, s.account_id,
       s.trigger_data, s.composio_trigger_ids, s.resolution, s.conditions, s.match, s.gate,
       s.gate_skipped_count, s.cooldown_seconds, s.repeat_cooldown, s.max_fires, s.expires_at,
       s.fire_count, s.last_event_at, s.created_at, s.updated_at
FROM todo_trigger_subscriptions s
JOIN todos t ON t.id = s.todo_id
LEFT JOIN app_of_trigger app ON app.trigger_name = s.trigger_name
WHERE NOT t.completed
"""

_WORKFLOW_TRIGGERS = f"""
INSERT INTO task_triggers (
    id, task_id, user_id, kind, set_by, cron, timezone, next_fire_at, trigger_name, integration_id, config,
    provider_trigger_ids, resolution, gate, gate_skipped_count, max_fires, expires_at, fire_count,
    last_event_at, created_at, updated_at
)
SELECT {_TRIGGER_ID.format(key="w.id || '/when'")}, w.id, w.user_id, k.kind, 'user',
       CASE WHEN k.kind = 'schedule' THEN w.trigger_cron_expression END,
       CASE WHEN k.kind = 'schedule' THEN w.trigger_timezone END,
       CASE WHEN k.kind = 'schedule' AND w.activated THEN w.trigger_next_run END,
       CASE WHEN k.kind = 'event' THEN w.trigger_name END,
       CASE WHEN k.kind = 'event' THEN app.integration_id END,
       CASE WHEN k.kind = 'event' THEN w.trigger_data END,
       CASE WHEN k.kind = 'event' THEN coalesce(w.trigger_composio_trigger_ids, '{{}}') ELSE '{{}}' END,
       CASE WHEN k.kind = 'event' THEN
           CASE WHEN coalesce(cardinality(w.trigger_composio_trigger_ids), 0) > 0
                THEN 'trigger_id' ELSE 'account' END END,
       CASE WHEN k.kind = 'event' THEN w.gate END,
       w.gate_skipped_count, w.max_occurrences, w.stop_after, w.occurrence_count,
       w.trigger_last_event_at, w.created_at, w.updated_at
FROM workflows w
JOIN kept_workflow kept ON kept.id = w.id
LEFT JOIN app_of_trigger app ON app.trigger_name = w.trigger_name
CROSS JOIN LATERAL (
    SELECT CASE WHEN w.trigger_cron_expression IS NOT NULL AND w.trigger_type = 'schedule' THEN 'schedule'
                WHEN w.trigger_name IS NOT NULL AND w.trigger_type = 'integration' THEN 'event' END AS kind
) k
WHERE k.kind IS NOT NULL
"""

_REMINDER_TRIGGERS = f"""
INSERT INTO task_triggers (
    id, task_id, user_id, kind, set_by, cron, timezone, next_fire_at, max_fires, expires_at,
    fire_count, created_at, updated_at
)
SELECT {_TRIGGER_ID.format(key="r.id || '/when'")}, r.id, r.user_id, 'schedule', 'user', r.repeat,
       own.name, CASE WHEN r.status = 'scheduled' THEN r.scheduled_at END, r.max_occurrences,
       -- Every reminder once got an end 180 days out that nobody asked for; one a person chose is a
       -- whole second, a computed one is not.
       CASE WHEN r.stop_after - r.created_at BETWEEN interval '180 days' - interval '1 minute'
                                                 AND interval '180 days' + interval '1 minute'
             AND date_trunc('second', r.stop_after) <> r.stop_after
            THEN NULL ELSE r.stop_after END,
       r.occurrence_count, r.created_at, r.updated_at
FROM reminders r LEFT JOIN pg_timezone_names own ON own.name = r.timezone
WHERE r.status <> 'cancelled' AND r.repeat IS NOT NULL
"""

_CHILDREN = (
    # Checklists keep their order, renumbered from 0 where a delete had left a hole.
    """
    INSERT INTO task_checklist (task_id, id, position, title, completed, created_at, updated_at)
    SELECT todo_id, id, row_number() OVER (PARTITION BY todo_id ORDER BY position) - 1,
           title, completed, created_at, updated_at
    FROM todo_subtasks
    """,
    """
    INSERT INTO task_links (task_id, related_task_id, user_id, position)
    SELECT r.todo_id, r.referenced_todo_id, a.user_id, r.position
    FROM todo_references r
    JOIN todos a ON a.id = r.todo_id
    JOIN todos b ON b.id = r.referenced_todo_id AND b.user_id = a.user_id
    WHERE a.id <> b.id
    """,
    """
    INSERT INTO task_documents (task_id, kind, body, updated_at)
    SELECT t.id, d.kind, d.body, t.updated_at
    FROM todos t
    CROSS JOIN LATERAL (VALUES ('canvas', t.canvas_content), ('activity', t.activity_content),
        ('observations', t.observations_content), ('log', t.log_content)) AS d (kind, body)
    WHERE nullif(d.body, '') IS NOT NULL
    """,
    """
    INSERT INTO task_mail_cursors (task_id, account, processed_at)
    SELECT todo_id, account, processed_at FROM todo_inbox_desk_accounts
    """,
    """
    INSERT INTO task_asked_once (task_id, question, asked_on)
    SELECT todo_id, question, asked_on FROM todo_inbox_desk_questions
    """,
    """
    INSERT INTO task_apps (task_id, integration_id, position)
    SELECT task_id, integration_id, row_number() OVER (PARTITION BY task_id ORDER BY place) - 1
    FROM (
        SELECT w.id AS task_id, app.id AS integration_id, min(app.place) AS place
        FROM workflows w
        JOIN kept_workflow k ON k.id = w.id
        CROSS JOIN LATERAL unnest(w.integration_ids || w.blocked_on_integrations)
            WITH ORDINALITY AS app (id, place)
        JOIN integrations i ON i.integration_id = app.id
        GROUP BY w.id, app.id
    ) named
    """,
    f"""
    INSERT INTO task_trigger_skips (trigger_id, event, at, certainty)
    SELECT {_TRIGGER_ID.format(key="s.workflow_id || '/when'")}, s.event, s.at, s.certainty
    FROM workflow_gate_skips s
    WHERE EXISTS (SELECT 1 FROM task_triggers t
                  WHERE t.id = {_TRIGGER_ID.format(key="s.workflow_id || '/when'")})
    ORDER BY s.id
    """,
    """
    INSERT INTO task_trigger_skips (trigger_id, event, at, certainty)
    SELECT s.subscription_id, s.event, s.at, s.certainty
    FROM todo_watch_gate_skips s JOIN task_triggers t ON t.id = s.subscription_id
    ORDER BY s.id
    """,
    """
    INSERT INTO task_trigger_holds (trigger_id, subject, claimed_at)
    SELECT c.subscription_id, c.subject, c.claimed_at
    FROM todo_watch_repeat_claims c JOIN task_triggers t ON t.id = c.subscription_id
    """,
)

#: A task runs once at a time, so of several rows still "running" only the newest can be live;
#: the others belong to runs whose worker died.
_RUNS = f"""
INSERT INTO task_runs (
    id, task_id, user_id, trigger_id, cause, status, end_reason, scheduled_for, started_at,
    completed_at, lease_expires_at, begun_at, summary, error_message, trace, conversation_id, run_mode, playbook_id,
    playbook_reason, delivery, notification_id, updated_at
)
SELECT e.execution_id, e.workflow_id, e.user_id, w.id,
       CASE e.trigger_type WHEN 'manual' THEN 'manual' WHEN 'integration' THEN 'event'
            WHEN 'todo_trigger' THEN 'event' ELSE 'schedule' END,
       CASE WHEN e.is_dead THEN 'failed' ELSE e.status END,
       CASE WHEN e.is_dead THEN 'interrupted' ELSE e.end_reason END,
       e.scheduled_for, e.started_at,
       CASE WHEN e.is_dead THEN e.started_at ELSE e.completed_at END,
       CASE WHEN e.status = 'running' AND NOT e.is_dead THEN now() END,
       CASE WHEN e.status <> 'skipped' THEN e.started_at END,
       e.summary, e.error_message, e.trace, e.conversation_id, e.run_mode, e.playbook_id,
       e.playbook_reason, e.delivery, e.notification_id, e.updated_at
FROM (
    SELECT *, status = 'running' AND row_number() OVER (
        PARTITION BY workflow_id, status ORDER BY started_at DESC, execution_id DESC) > 1 AS is_dead
    FROM workflow_executions
) e
JOIN kept_workflow k ON k.id = e.workflow_id
LEFT JOIN task_triggers w
  ON w.id = {_TRIGGER_ID.format(key="e.workflow_id || '/when'")} AND e.trigger_type <> 'manual'
"""

#: Every run so far counts as seen: a red mark on the first day would be about old news.
_SEEN = """
UPDATE tasks t SET seen_run_id = newest.id
FROM (SELECT DISTINCT ON (task_id) task_id, id FROM task_runs ORDER BY task_id, started_at DESC, id DESC) newest
WHERE newest.task_id = t.id
"""

_TEMPLATES = (
    """
    INSERT INTO task_templates (
        id, user_id, slug, title, summary, body, icon, icon_color, trigger, delivery, categories,
        is_featured, published_at, created_at, updated_at
    )
    SELECT w.id, CASE WHEN w.is_explore THEN NULL ELSE w.user_id END,
           CASE WHEN w.is_public THEN w.slug END,
           w.title, w.description, coalesce(nullif(w.prompt, ''), w.description), w.icon,
           CASE WHEN lower(w.icon_color) ~ '^#[0-9a-f]{6}$' THEN lower(w.icon_color) END,
           CASE w.trigger_type
               WHEN 'schedule' THEN jsonb_build_object('kind', 'schedule', 'cron', w.trigger_cron_expression)
               WHEN 'integration' THEN jsonb_strip_nulls(jsonb_build_object(
                   'kind', 'event', 'trigger_name', w.trigger_name, 'config', w.trigger_data,
                   'only_if', w.gate ->> 'condition')) END,
           w.delivery, coalesce(w.use_case_categories, '{}'), w.is_explore,
           w.created_at, w.created_at, w.updated_at
    FROM workflows w WHERE w.is_explore OR w.is_public
    """,
    """
    INSERT INTO task_template_apps (template_id, integration_id, position)
    SELECT w.id, app.id, min(app.place) - 1
    FROM workflows w
    CROSS JOIN LATERAL unnest(w.integration_ids) WITH ORDINALITY AS app (id, place)
    JOIN integrations i ON i.integration_id = app.id
    WHERE w.is_explore OR w.is_public
    GROUP BY w.id, app.id
    """,
)

#: What must be true of the new tables, each as a count that has to be 0.
_CHECKS = """
DO $$
DECLARE
    found record;
    problems text := '';
BEGIN
    FOR found IN
        SELECT 'todos not moved' AS what, count(*) AS n FROM todos t
            WHERE NOT EXISTS (SELECT 1 FROM tasks k WHERE k.id = t.id AND k.user_id = t.user_id)
        UNION ALL SELECT 'todos whose done state changed', count(*) FROM todos t JOIN tasks k USING (id)
            WHERE t.completed <> (k.completed_at IS NOT NULL)
        UNION ALL SELECT 'workflows not moved', count(*) FROM workflows w
            WHERE w.user_id IS NOT NULL AND NOT w.is_explore AND w.source_todo_id IS NULL
              AND NOT EXISTS (SELECT 1 FROM tasks k WHERE k.id = w.id AND k.user_id = w.user_id)
        UNION ALL SELECT 'workflows whose on/off state changed', count(*) FROM workflows w JOIN tasks k USING (id)
            WHERE w.activated <> (k.paused_at IS NULL)
        UNION ALL SELECT 'reminders not moved', count(*) FROM reminders r
            WHERE r.status <> 'cancelled' AND NOT EXISTS (SELECT 1 FROM tasks k WHERE k.id = r.id)
        UNION ALL SELECT 'runs of a kept workflow not moved', count(*) FROM workflow_executions e
            JOIN tasks k ON k.id = e.workflow_id
            WHERE NOT EXISTS (SELECT 1 FROM task_runs r WHERE r.id = e.execution_id)
        UNION ALL SELECT 'checklist items not moved', count(*) FROM todo_subtasks s
            WHERE NOT EXISTS (SELECT 1 FROM task_checklist c WHERE c.task_id = s.todo_id AND c.id = s.id)
        UNION ALL SELECT 'live watches not moved', count(*) FROM todo_trigger_subscriptions s
            JOIN todos t ON t.id = s.todo_id
            WHERE NOT t.completed AND NOT EXISTS (SELECT 1 FROM task_triggers g WHERE g.id = s.id)
        UNION ALL SELECT 'workflows that lost what starts them', count(*) FROM workflows w JOIN tasks k USING (id)
            WHERE (w.trigger_type = 'schedule' AND w.trigger_cron_expression IS NOT NULL
                   OR w.trigger_type = 'integration' AND w.trigger_name IS NOT NULL)
              AND NOT EXISTS (SELECT 1 FROM task_triggers g WHERE g.task_id = w.id)
        UNION ALL SELECT 'next runs that moved', count(*) FROM workflows w
            JOIN task_triggers g ON g.task_id = w.id AND g.kind = 'schedule'
            WHERE w.activated AND g.next_fire_at IS DISTINCT FROM w.trigger_next_run
        UNION ALL SELECT 'due moments that moved by a minute or more', count(*)
            FROM todos t JOIN tasks k USING (id)
            WHERE k.due_time IS NOT NULL AND abs(extract(epoch FROM k.due_at - t.due_date)) >= 60
        UNION ALL SELECT 'chats that lost their task', count(*) FROM conversations c JOIN tasks k ON k.id = c.todo_id
            WHERE c.task_id IS DISTINCT FROM c.todo_id
        UNION ALL SELECT 'GAIA notes that changed', count(*) FROM todos t
            WHERE nullif(t.canvas_content, '') IS DISTINCT FROM
                (SELECT d.body FROM task_documents d WHERE d.task_id = t.id AND d.kind = 'canvas')
    LOOP
        IF found.n > 0 THEN
            problems := problems || format(E'\\n  %s: %s', found.what, found.n);
        END IF;
    END LOOP;
    IF problems <> '' THEN
        RAISE EXCEPTION 'tasks were not filled correctly, nothing was changed:%', problems;
    END IF;
END $$
"""

#: What pointed at a todo, workflow or reminder now points at the task it became. A workflow may have
#: had several chats; its newest is the one its next run goes on in.
_LINKS = (
    """
    UPDATE conversations c SET task_id = c.todo_id
    FROM tasks k WHERE k.id = c.todo_id AND k.user_id = c.user_id
    """,
    """
    UPDATE conversations c SET task_id = newest.workflow_id
    FROM (SELECT DISTINCT ON (v.workflow_id) v.conversation_id, v.workflow_id
          FROM conversations v JOIN tasks k ON k.id = v.workflow_id AND k.user_id = v.user_id
          WHERE v.system_purpose = 'workflow_execution' AND v.todo_id IS NULL
          ORDER BY v.workflow_id, coalesce(v.activity_at, v.created_at) DESC, v.conversation_id) newest
    WHERE newest.conversation_id = c.conversation_id
    """,
    """
    UPDATE notifications n SET request_task_id = k.id
    FROM tasks k
    WHERE k.id = coalesce(n.request_todo_id, n.request_workflow_id, n.request_reminder_id)
      AND k.user_id = n.user_id
    """,
    """
    UPDATE waits w SET waiter = 'task', waiter_task_id = k.id, waiter_todo_id = NULL, waiter_workflow_id = NULL
    FROM tasks k WHERE k.id = coalesce(w.waiter_todo_id, w.waiter_workflow_id) AND k.user_id = w.user_id
    """,
    """
    UPDATE approval_ledger a SET owner_run_type = 'task'
    FROM tasks k
    WHERE a.outcome IS NULL AND a.owner_run_type IN ('todo', 'workflow') AND k.id = a.owner_id
      AND k.user_id = a.user_id
    """,
    """
    UPDATE pending_brief_items p SET task_id = k.id
    FROM tasks k WHERE k.id = coalesce(p.todo_id, p.workflow_id) AND k.user_id = p.user_id
    """,
    """
    UPDATE signal_memory SET external_id = 'task:' || split_part(external_id, ':', 2)
    WHERE integration_id IS NULL AND external_id ~ '^(todo|workflow|reminder):'
    """,
)

_FILL = (
    _ZONES,
    _APPS,
    _DUES,
    _KEPT,
    _TODOS,
    _WORKFLOWS,
    _REMINDERS,
    _TODO_CLOCKS,
    _TODO_EVENTS,
    _WORKFLOW_TRIGGERS,
    _REMINDER_TRIGGERS,
    *_CHILDREN,
    _RUNS,
    _SEEN,
    *_TEMPLATES,
    *_LINKS,
    _CHECKS,
    "-- squawk-ignore ban-drop-table\nDROP TABLE zone_of, app_of_trigger, due_of, kept_workflow",
)

#: The tables the revision before this made, children before their parents.
_TABLES = (
    "task_template_apps",
    "task_trigger_holds",
    "task_trigger_skips",
    "task_webhooks",
    "task_watch_items",
    "task_watches",
    "task_events",
    "task_runs",
    "task_triggers",
    "task_mail_cursors",
    "task_asked_once",
    "task_documents",
    "task_apps",
    "task_links",
    "task_checklist",
    "tasks",
    "task_templates",
)


def upgrade() -> None:
    for statement in _FILL:
        op.execute(statement)


#: The todo or workflow a waiting question or approval came from, named again.
_UNLINK = (
    """
    UPDATE waits w SET waiter = 'todo', waiter_todo_id = t.id, waiter_task_id = NULL
    FROM todos t WHERE t.id = w.waiter_task_id
    """,
    """
    UPDATE waits w SET waiter = 'workflow', waiter_workflow_id = f.id, waiter_task_id = NULL
    FROM workflows f WHERE f.id = w.waiter_task_id
    """,
    "DELETE FROM waits WHERE waiter = 'task'",
    """
    UPDATE approval_ledger a SET owner_run_type =
        CASE WHEN EXISTS (SELECT 1 FROM workflows f WHERE f.id = a.owner_id) THEN 'workflow' ELSE 'todo' END
    WHERE a.owner_run_type = 'task'
    """,
)


def downgrade() -> None:
    for statement in _UNLINK:
        op.execute(statement)
    # The rows came from todos, workflows and reminders, which this revision never changed.
    op.execute("UPDATE tasks SET seen_run_id = NULL WHERE seen_run_id IS NOT NULL")
    for table in _TABLES:
        op.execute(f"DELETE FROM {table}")
