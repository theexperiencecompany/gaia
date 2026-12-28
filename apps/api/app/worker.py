from typing import cast

from arq import cron
from arq.typing import WorkerSettingsBase
import arq.worker
from arq.worker import Worker, func

from app.constants.delivery_alerts import (
    RECORD_DELIVERY_FAILURE_TASK,
    REFRESH_DELIVERY_INCIDENT_TASK,
)
from app.constants.email import (
    SIGNUP_EMAIL_TASK,
)
from app.constants.mcp import RENEW_MCP_GRANT_TASK
from app.constants.memory import MEMORY_IMPORT_RESULT_TTL_SECONDS, MEMORY_IMPORT_TASK
from app.constants.notifications import (
    ASK_BATCH_MAX_TRIES,
    ASK_BATCH_TASK,
    DEFERRED_CHAT_MESSAGE_TASK,
    PUSH_BADGE_TASK,
    PUSH_RECEIPTS_MAX_TRIES,
    PUSH_RECEIPTS_TASK,
    PUSH_SEND_MAX_TRIES,
    PUSH_SEND_TASK,
    RING_FOR_APPROVAL_TASK,
    RING_FOR_REPLY_TASK,
    TELL_TASK,
    TELL_WORKER_MAX_TRIES,
)
from app.constants.onboarding import INTELLIGENCE_TASK
from app.constants.platform_links import DAY_ZERO_HELLO_TASK
from app.constants.scouts import FORGET_SCOUT_TASK, LEARN_SCOUT_TASK
from app.constants.timeline import Kind
from app.constants.todos import (
    EXECUTE_TRACKED_TODO_TASK,
    EXPIRE_TRIGGER_SUBSCRIPTION_TASK,
    PROVISION_APP_LEARNER_TASK,
    PROVISION_INBOX_DESK_TASK,
    TODO_RUN_FINISH_MAX_TRIES,
    TODO_RUN_FINISH_TASK,
)
from app.constants.user_activity import REACTIVATE_USER_MAX_TRIES, REACTIVATE_USER_TASK
from app.constants.waits import RESUME_WAITER_MAX_TRIES, RESUME_WAITER_TASK
from app.constants.workflows import RESUME_PAUSED_WORK_TASK
from app.db.tables.automation import WorkflowRow
from app.db.tables.productivity import ReminderRow
from app.db.timeline_rules import NotRecorded
from app.services.timeline.job import NoProof, Work
from app.workers.config.worker_settings import WorkerFunction, WorkerSettings
from app.workers.task_envelope import arq_task
from app.workers.tasks import (
    backfill_active_users,
    backfill_user_memories,
    check_inactive_users,
    cleanup_expired_reminders,
    cleanup_stuck_personalization,
    deliver_signup_emails,
    execute_workflow_by_id,
    fill_missing_vectors,
    generate_workflow_steps,
    import_memories,
    learn_memory_patterns,
    process_gmail_emails_to_memory,
    process_onboarding_intelligence_task,
    process_reminder,
    process_workflow_generation_task,
    promote_usage_badges,
    prune_checkpoint_versions,
    prune_inactive_sessions,
    reconcile_integrations,
    refresh_lab_sandboxes,
    regenerate_workflow_steps,
    run_nurture_sequence_task,
    sweep_abandoned_imessage_registrations,
    sweep_expired_memories,
    sweep_idle_sandboxes,
    sweep_undelivered_signup_emails,
)
from app.workers.tasks.account_deletion_tasks import account_erasure_cron
from app.workers.tasks.app_learner_tasks import provision_app_learner_task
from app.workers.tasks.apple_notification_tasks import replay_missed_apple_notifications
from app.workers.tasks.ask_batch_tasks import deliver_ask_batch
from app.workers.tasks.briefing_retention_tasks import sweep_expired_briefings
from app.workers.tasks.broadcast_tasks import broadcasts_cron
from app.workers.tasks.conversation_retention_tasks import drop_expired_tool_outputs
from app.workers.tasks.conversation_sweep_tasks import (
    conversation_sweep_cron,
    sweep_step_conversations,
)
from app.workers.tasks.day_zero_hello_tasks import send_day_zero_hello
from app.workers.tasks.delivery_alert_tasks import (
    record_delivery_failure,
    refresh_delivery_incident_task,
)
from app.workers.tasks.device_tasks import warm_device_servers
from app.workers.tasks.executor_tasks import continue_executor_run
from app.workers.tasks.inbox_desk_tasks import (
    provision_inbox_desk_task,
)
from app.workers.tasks.maintenance_sweep_tasks import maintenance_sweep_tracked_todos
from app.workers.tasks.mcp_grant_tasks import renew_mcp_grant, renew_mcp_grants
from app.workers.tasks.outbox_tasks import outbox_drain_cron
from app.workers.tasks.paused_work_tasks import resume_paused_work_task
from app.workers.tasks.proactive_delivery_tasks import (
    deliver_deferred_chat_message,
)
from app.workers.tasks.product_total_tasks import product_totals_cron
from app.workers.tasks.purge_tasks import purge_expired_rows
from app.workers.tasks.push_tasks import check_push_receipts, send_push
from app.workers.tasks.ring_tasks import ring_for_approval, ring_for_reply, send_badge
from app.workers.tasks.scheduler_recovery_tasks import rescan_pending_scheduled_tasks
from app.workers.tasks.scout_tasks import forget_scout_task, learn_scout_task
from app.workers.tasks.tell_tasks import tell_user_job
from app.workers.tasks.timeline_tasks import timeline_crons
from app.workers.tasks.tracked_todo_tasks import (
    continue_tracked_todo,
    execute_tracked_todo,
    finish_tracked_todo_run,
    resume_tracked_todo,
    safety_net_check_orphaned_todos,
)
from app.workers.tasks.trigger_dispatch_tasks import dispatch_todo_subscriptions
from app.workers.tasks.trigger_expiry_tasks import (
    expire_trigger_subscription,
    safety_net_expire_trigger_subscriptions,
)
from app.workers.tasks.user_tasks import reactivate_user_task
from app.workers.tasks.wait_tasks import resume_waiter
from app.workers.tasks.workflow_tasks import continue_workflow_fire

#: No later entry would show that the job did what it says.
_ITS_OWN_WORD = NoProof("nothing it leaves behind is an entry of its own")

# Every task runs in the standard envelope: one wide event, its Prometheus latency, and the
# timeline entry it declares (Work), or why the user is told nothing (NotRecorded).
_process_reminder = arq_task(
    process_reminder,
    timeline=Work(
        Kind.REMINDER_SENT, proof=(Kind.NOTIFICATION_SENT, Kind.MESSAGE_SENT), on=ReminderRow
    ),
)
_cleanup_expired_reminders = arq_task(
    cleanup_expired_reminders,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_sweep_step_conversations = arq_task(
    sweep_step_conversations,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_check_inactive_users = arq_task(
    check_inactive_users, timeline=NotRecorded("each thing it switches off is recorded")
)
# Named from the constant mark_user_seen enqueues by, so the two cannot drift.
_reactivate_user = func(
    arq_task(
        reactivate_user_task, timeline=NotRecorded("each thing it switches back on is recorded")
    ),
    name=REACTIVATE_USER_TASK,
    max_tries=REACTIVATE_USER_MAX_TRIES,
)
_process_workflow_generation_task = arq_task(
    process_workflow_generation_task,
    timeline=Work(Kind.WORKFLOW_PLANNED, proof=_ITS_OWN_WORD),
)
# max_tries=2: one crash redelivery (admission + batch drain dedupe it);
# in-body failures never raise, so attempt 2 only follows process loss.
_execute_workflow_by_id = func(
    arq_task(
        execute_workflow_by_id,
        timeline=NotRecorded("the run it makes is recorded (workflow_executions)"),
    ),
    max_tries=2,
)
_regenerate_workflow_steps = arq_task(
    regenerate_workflow_steps,
    timeline=Work(Kind.WORKFLOW_PLANNED, proof=_ITS_OWN_WORD, on=WorkflowRow),
)
_generate_workflow_steps = arq_task(
    generate_workflow_steps,
    timeline=Work(Kind.WORKFLOW_PLANNED, proof=_ITS_OWN_WORD, on=WorkflowRow),
)
_process_gmail_emails_to_memory = arq_task(
    process_gmail_emails_to_memory, timeline=Work(Kind.INBOX_SCANNED, proof=_ITS_OWN_WORD)
)
# The job id is per user and doubles as the "one run at a time" claim
# (`intelligence_job.personalization_job_id`); a kept result would make ARQ
# refuse the next enqueue for an hour after a failed run, so keep none.
_process_onboarding_intelligence_task = func(
    arq_task(
        process_onboarding_intelligence_task,
        timeline=Work(Kind.PROFILE_WRITTEN, proof=_ITS_OWN_WORD),
    ),
    name=INTELLIGENCE_TASK,
    keep_result=0,
)
_cleanup_stuck_personalization = arq_task(
    cleanup_stuck_personalization,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_reconcile_integrations = arq_task(
    reconcile_integrations,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_backfill_active_users = arq_task(
    backfill_active_users,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_backfill_user_memories = arq_task(
    backfill_user_memories,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
# keep_result: the settings page reads how the import ended from ARQ's own result.
_import_memories = func(
    arq_task(
        import_memories,
        timeline=Work(
            Kind.MEMORIES_IMPORTED, proof=NoProof("a list GAIA already knew changes nothing")
        ),
    ),
    name=MEMORY_IMPORT_TASK,
    keep_result=MEMORY_IMPORT_RESULT_TTL_SECONDS,
)
_sweep_idle_sandboxes = arq_task(
    sweep_idle_sandboxes,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_refresh_lab_sandboxes = arq_task(
    refresh_lab_sandboxes,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_prune_inactive_sessions = arq_task(
    prune_inactive_sessions,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_renew_mcp_grants = arq_task(
    renew_mcp_grants,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
# max_tries=1: the hourly job queues it again, and a repeat would spend a rotating refresh token twice.
# keep_result=0: the per-grant job id would otherwise block that next hour's re-queue.
_renew_mcp_grant = func(
    arq_task(
        renew_mcp_grant, timeline=NotRecorded("the app's own status says when a sign-in is lost")
    ),
    name=RENEW_MCP_GRANT_TASK,
    max_tries=1,
    keep_result=0,
)
_prune_checkpoint_versions = arq_task(
    prune_checkpoint_versions,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
# Named from the constant its per-occurrence job ids are built from.
_execute_tracked_todo = func(
    arq_task(
        execute_tracked_todo,
        timeline=NotRecorded("the run it makes is recorded (services/timeline/todo_runs.py)"),
    ),
    name=EXECUTE_TRACKED_TODO_TASK,
)
_provision_inbox_desk = func(
    arq_task(provision_inbox_desk_task, timeline=NotRecorded("the todo it makes is recorded")),
    name=PROVISION_INBOX_DESK_TASK,
)
_provision_app_learner = func(
    arq_task(provision_app_learner_task, timeline=NotRecorded("the workflow it makes is recorded")),
    name=PROVISION_APP_LEARNER_TASK,
)
# Named from the constant the connect path enqueues by.
_learn_scout = func(
    arq_task(learn_scout_task, timeline=Work(Kind.APP_LEARNED, proof=_ITS_OWN_WORD)),
    name=LEARN_SCOUT_TASK,
)
# Only drops what a disconnected app left behind.
_forget_scout = func(
    arq_task(
        forget_scout_task,
        timeline=NotRecorded("clean-up after an app was disconnected, which is recorded"),
        runs_for_leaving_owner=True,
    ),
    name=FORGET_SCOUT_TASK,
)
_resume_paused_work = func(
    arq_task(
        resume_paused_work_task, timeline=NotRecorded("each thing it switches back on is recorded")
    ),
    name=RESUME_PAUSED_WORK_TASK,
)
_resume_waiter = func(
    arq_task(resume_waiter, timeline=Work(Kind.WORK_RESUMED, proof=_ITS_OWN_WORD)),
    name=RESUME_WAITER_TASK,
    max_tries=RESUME_WAITER_MAX_TRIES,
)
# Named from the constant the ask queue enqueues by.
_deliver_ask_batch = func(
    arq_task(
        deliver_ask_batch,
        timeline=Work(
            Kind.QUESTION_SENT, proof=NoProof("the message it hands on is its own entry")
        ),
    ),
    name=ASK_BATCH_TASK,
    max_tries=ASK_BATCH_MAX_TRIES,
)
_resume_tracked_todo = arq_task(
    resume_tracked_todo, timeline=NotRecorded("part of the run it picks back up")
)
_continue_executor_run = arq_task(
    continue_executor_run, timeline=NotRecorded("part of the run it picks back up")
)
_continue_tracked_todo = arq_task(
    continue_tracked_todo, timeline=NotRecorded("part of the run it picks back up")
)
_continue_workflow_fire = arq_task(
    continue_workflow_fire, timeline=NotRecorded("part of the run it picks back up")
)
_dispatch_todo_subscriptions = arq_task(
    dispatch_todo_subscriptions,
    timeline=NotRecorded("part of the app event it sorts, which it ends"),
)
# keep_result=0: the per-subscription job id means a kept result blocks the safety net's re-arm.
_expire_trigger_subscription = func(
    arq_task(expire_trigger_subscription, timeline=NotRecorded("the watch it ends is recorded")),
    name=EXPIRE_TRIGGER_SUBSCRIPTION_TASK,
    keep_result=0,
)
_safety_net_expire_trigger_subscriptions = arq_task(
    safety_net_expire_trigger_subscriptions,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_safety_net_check_orphaned_todos = arq_task(
    safety_net_check_orphaned_todos,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_maintenance_sweep_tracked_todos = arq_task(
    maintenance_sweep_tracked_todos,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_rescan_pending_scheduled_tasks = arq_task(
    rescan_pending_scheduled_tasks,
    timeline=NotRecorded("queues again what was lost; the run says how late it was"),
)
_run_nurture_sequence_task = arq_task(
    run_nurture_sequence_task, timeline=NotRecorded("each email is its own entry")
)
_promote_usage_badges = arq_task(
    promote_usage_badges,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_sweep_abandoned_imessage_registrations = arq_task(
    sweep_abandoned_imessage_registrations,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_sweep_expired_memories = arq_task(
    sweep_expired_memories,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_learn_memory_patterns = arq_task(
    learn_memory_patterns,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_fill_missing_vectors = arq_task(
    fill_missing_vectors,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_sweep_expired_briefings = arq_task(
    sweep_expired_briefings,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_replay_missed_apple_notifications = arq_task(
    replay_missed_apple_notifications,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_purge_expired_rows = arq_task(
    purge_expired_rows,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
_drop_expired_tool_outputs = arq_task(
    drop_expired_tool_outputs,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
# Named from the constant platform linking enqueues it by, so the two cannot drift.
_send_day_zero_hello = func(
    arq_task(send_day_zero_hello, timeline=Work(Kind.HELLO_SENT, proof=(Kind.MESSAGE_SENT,))),
    name=DAY_ZERO_HELLO_TASK,
)
# keep_result=0: the per-user job id means a kept result blocks re-enqueue for
# an hour, including the hourly recovery sweep's retry of an ESP-rejected
# delivery. Re-runs are made harmless by delivery stamps, not by the result.
_deliver_signup_emails = func(
    arq_task(deliver_signup_emails, timeline=NotRecorded("each email is its own entry")),
    name=SIGNUP_EMAIL_TASK,
    keep_result=0,
)
_sweep_undelivered_signup_emails = arq_task(
    sweep_undelivered_signup_emails,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
# Named from the constants the support service enqueues by; each retries itself, bounded by max_tries.
_warm_device_servers = arq_task(
    warm_device_servers,
    timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
)
# Named from the constant delivery enqueues by; finish_tracked_todo_run bounds its own tries.
_finish_tracked_todo_run = func(
    arq_task(finish_tracked_todo_run, timeline=NotRecorded("part of the run it finishes")),
    name=TODO_RUN_FINISH_TASK,
    max_tries=TODO_RUN_FINISH_MAX_TRIES,
)
# tell_user_job bounds its own write tries; the worker allows the one extra pickup a cancelled last write takes.
_tell_user = func(
    arq_task(
        tell_user_job,
        timeline=Work(Kind.RESULT_TOLD, proof=(Kind.MESSAGE_SENT, Kind.NOTIFICATION_SENT)),
    ),
    name=TELL_TASK,
    max_tries=TELL_WORKER_MAX_TRIES,
)
# Named from the constant post_to_platform_chat schedules quiet-hours deliveries by.
_deliver_deferred_chat_message = func(
    arq_task(
        deliver_deferred_chat_message,
        timeline=NotRecorded("the message it lets go is its own entry"),
    ),
    name=DEFERRED_CHAT_MESSAGE_TASK,
)
# Named from the constants their producers enqueue by.
_send_push = func(
    arq_task(
        send_push,
        timeline=Work(Kind.PUSH_SENT, proof=NoProof("what the phone answers is its own entry")),
    ),
    name=PUSH_SEND_TASK,
    max_tries=PUSH_SEND_MAX_TRIES,
)
_check_push_receipts = func(
    arq_task(check_push_receipts, timeline=Work(Kind.PUSH_RECEIVED, proof=_ITS_OWN_WORD)),
    name=PUSH_RECEIPTS_TASK,
    max_tries=PUSH_RECEIPTS_MAX_TRIES,
)
_ring_for_reply = func(
    arq_task(ring_for_reply, timeline=NotRecorded("the push it sends is its own entry")),
    name=RING_FOR_REPLY_TASK,
)
_ring_for_approval = func(
    arq_task(ring_for_approval, timeline=NotRecorded("the push it sends is its own entry")),
    name=RING_FOR_APPROVAL_TASK,
)
_send_badge = func(
    arq_task(send_badge, timeline=NotRecorded("a number on an app icon")),
    name=PUSH_BADGE_TASK,
    max_tries=PUSH_SEND_MAX_TRIES,
)
_record_delivery_failure = func(
    arq_task(
        record_delivery_failure,
        timeline=NotRecorded("our alert; the message that failed says so itself"),
    ),
    name=RECORD_DELIVERY_FAILURE_TASK,
)
_refresh_delivery_incident = func(
    arq_task(
        refresh_delivery_incident_task,
        timeline=NotRecorded("our own alert; the message that failed says so itself"),
    ),
    name=REFRESH_DELIVERY_INCIDENT_TASK,
)

__all__ = ["TASK_FUNCTIONS", "build_main_worker"]

# Every job on the default queue. Brief fires and scout refreshes have their
# own queue workers (app.workers.queue_workers), started beside this one by the API lifespan.
TASK_FUNCTIONS: list[WorkerFunction] = [
    _sweep_step_conversations,
    _process_reminder,
    _cleanup_expired_reminders,
    _check_inactive_users,
    _reactivate_user,
    _run_nurture_sequence_task,
    _process_workflow_generation_task,
    _execute_workflow_by_id,
    _regenerate_workflow_steps,
    _generate_workflow_steps,
    _process_gmail_emails_to_memory,
    _process_onboarding_intelligence_task,
    _cleanup_stuck_personalization,
    _reconcile_integrations,
    _sweep_idle_sandboxes,
    _refresh_lab_sandboxes,
    _prune_inactive_sessions,
    _renew_mcp_grants,
    _renew_mcp_grant,
    _prune_checkpoint_versions,
    _execute_tracked_todo,
    _resume_tracked_todo,
    _continue_executor_run,
    _continue_tracked_todo,
    _continue_workflow_fire,
    _finish_tracked_todo_run,
    _tell_user,
    _deliver_deferred_chat_message,
    _send_push,
    _check_push_receipts,
    _ring_for_reply,
    _ring_for_approval,
    _send_badge,
    _dispatch_todo_subscriptions,
    _expire_trigger_subscription,
    _backfill_active_users,
    _backfill_user_memories,
    _import_memories,
    _send_day_zero_hello,
    _promote_usage_badges,
    _sweep_abandoned_imessage_registrations,
    _sweep_expired_memories,
    _learn_memory_patterns,
    _fill_missing_vectors,
    _replay_missed_apple_notifications,
    _sweep_expired_briefings,
    _purge_expired_rows,
    _drop_expired_tool_outputs,
    _deliver_signup_emails,
    _sweep_undelivered_signup_emails,
    _warm_device_servers,
    _provision_inbox_desk,
    _provision_app_learner,
    _learn_scout,
    _forget_scout,
    _resume_paused_work,
    _resume_waiter,
    _deliver_ask_batch,
    _record_delivery_failure,
    _refresh_delivery_incident,
]
WorkerSettings.functions = TASK_FUNCTIONS

WorkerSettings.cron_jobs = [
    # Every minute: a reply whose turn died mid-stream reads as failed, not in progress forever.
    # Every 15s: a step-run conversation a dead process left is answered, and its lost work reported.
    conversation_sweep_cron(),
    # Every 10s: what a committed change owes (billing follow-ups, emails) runs within seconds.
    outbox_drain_cron(),
    broadcasts_cron(),
    # Every five minutes: what died or never started is told to the user it was for.
    *timeline_crons(),
    # Hourly: accounts deleted 14 days ago are erased, and one that failed is tried again.
    account_erasure_cron(),
    # Nightly: yesterday's use, counted without a user id, so an erased account never changes it.
    product_totals_cron(),
    cron(
        _cleanup_expired_reminders,
        hour=0,  # At midnight
        minute=0,
        second=0,
    ),
    cron(
        _check_inactive_users,
        hour=9,  # At 9 AM
        minute=0,
        second=0,
    ),
    # Hourly so every user is evaluated at 9am in their own timezone; the
    # engine itself filters to users whose local hour matches.
    cron(
        _run_nurture_sequence_task,
        minute=10,
        second=0,
    ),
    cron(
        _cleanup_stuck_personalization,
        minute={0, 30},  # Every 30 minutes
        second=0,
    ),
    # Daily, off the top of the hour: heal lost OAuth callbacks and confirm
    # everything else against its provider.
    cron(
        _reconcile_integrations,
        hour=4,
        minute=15,
        second=0,
    ),
    cron(
        _sweep_idle_sandboxes,
        minute=0,  # Hourly
        second=0,
    ),
    # Keep-warm for AGENT_LAB users: saves the agents' home and renews the
    # sandbox before E2B's lifetime cap ends it (see SANDBOX_LAB_RENEW_WHEN_SECONDS_LEFT).
    cron(
        _refresh_lab_sandboxes,
        minute={0, 10, 20, 30, 40, 50},
        second=0,
    ),
    # Hourly, off the top of the hour so it does not pile onto the other sweeps.
    # A registration abandoned mid-connect holds a shared-pool seat until this runs.
    cron(
        _sweep_abandoned_imessage_registrations,
        minute=20,
        second=0,
    ),
    # Hourly: a grant is refreshed before its access token dies, not by the call that finds it dead.
    cron(
        _renew_mcp_grants,
        minute=35,
        second=0,
    ),
    cron(
        _prune_inactive_sessions,
        hour=3,  # Daily at 03:00 UTC
        minute=0,
        second=0,
    ),
    cron(
        _prune_checkpoint_versions,
        hour=4,  # Daily at 04:30 UTC (low traffic, after session prune)
        minute=30,
        second=0,
    ),
    cron(_safety_net_check_orphaned_todos, minute={0, 30}, second=0),
    # Recovery safety net: end subscriptions whose expiry job was lost or failed.
    cron(
        _safety_net_expire_trigger_subscriptions,
        minute={10, 40},
        second=0,
    ),
    cron(
        _maintenance_sweep_tracked_todos,
        hour={0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22},
        minute=15,
        second=0,
    ),
    # Recovery safety net: re-enqueue due scheduled tasks whose ARQ job was lost
    # (Redis eviction/flush). Idempotent via the deterministic _job_id.
    cron(_rescan_pending_scheduled_tasks, minute={0, 30}, second=0),
    # Seed long-term memory for active pre-launch users (capped per run; the
    # marker makes it resume and pick up returning users).
    cron(
        _backfill_active_users,
        hour=4,  # Daily at 04:00 UTC (low traffic)
        minute=0,
        second=0,
    ),
    # First-time badge-tier promotions (monotonic + idempotent, so a missed or
    # doubled run is harmless). After the day's rollups have settled.
    cron(
        _promote_usage_badges,
        hour=5,  # Daily at 05:00 UTC
        minute=0,
        second=0,
    ),
    # Finish the signup deliveries of anyone whose enqueue was lost (a Redis
    # hiccup during signup) or whose job failed. Hourly, off the other sweeps'
    # minutes; idempotent via the per-user job id and the delivery stamps.
    cron(
        _sweep_undelivered_signup_emails,
        minute=40,
        second=0,
    ),
    # Retire memories whose forget_after has passed. Without this, expiry is
    # only a read-time filter: an expired fact stays in the folder tree, the
    # plan cap count, the workspace projection and the rendered agenda.
    cron(
        _sweep_expired_memories,
        hour=2,  # Daily at 02:00 UTC, before the session/checkpoint prunes
        minute=0,
        second=0,
    ),
    # What users keep doing, concluded from what they did. After the sweep, so an expired
    # or duplicate memory is not counted as another time it happened.
    cron(
        _learn_memory_patterns,
        hour=2,
        minute=20,
        second=0,
    ),
    # Vectors the pgvector write path missed (a failed embed, rows the previous release wrote
    # during a deploy). Hourly, off the other sweeps' minutes; idempotent.
    cron(
        _fill_missing_vectors,
        minute=50,
        second=0,
    ),
    # Briefs past their year of retention, each with its edition image (a retention
    # purge would strand the image). Daily, off the other 02:00 sweep's minute.
    cron(
        _sweep_expired_briefings,
        hour=2,
        minute=45,
        second=0,
    ),
    # Daily, off the other 05:00 job's minute: what Apple could not deliver during an outage.
    cron(
        _replay_missed_apple_notifications,
        hour=5,
        minute=25,
        second=0,
    ),
    # Rows past their table's retention (app/db/retention.py). Hourly,
    # so no table holds more than an hour past its retention.
    cron(_purge_expired_rows, minute=50, second=0),
    # Tool outputs and thinking on cards past their 30 days, the cards kept. Daily, between
    # the 03:00 session prune and the 04:00 backfill.
    cron(
        _drop_expired_tool_outputs,
        hour=3,
        minute=30,
        second=0,
    ),
]


def build_main_worker() -> Worker:
    """Build the arq Worker for the shared queue and every cron; signals stay with uvicorn."""
    # Looked up at call time: init_sentry swaps arq.worker.create_worker for its ArqIntegration.
    # arq reads the settings class attribute by attribute; its Protocol also names the
    # on_startup/on_shutdown hooks this process has no use for.
    settings_cls = cast("type[WorkerSettingsBase]", WorkerSettings)
    return arq.worker.create_worker(settings_cls, handle_signals=False)
