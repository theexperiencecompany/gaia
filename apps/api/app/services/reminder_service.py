"""Reminder scheduler for managing reminder tasks."""

from datetime import UTC, datetime
import hashlib
import json
from typing import override

from app.constants.reminders import (
    REMINDER_CREATE_LOCK_ACQUIRE_TIMEOUT_SECONDS,
    REMINDER_CREATE_LOCK_LEASE_SECONDS,
    REMINDER_CREATE_LOCK_MAX_HOLD_SECONDS,
    REMINDER_CREATE_LOCK_PREFIX,
    REMINDER_CREATE_LOCK_RENEW_SECONDS,
    REMINDER_SNOOZE,
)
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.notifications import notification_repository
from app.db.repositories.reminders import reminder_repository
from app.models.notification.details_models import ReminderNotification
from app.models.reminder_models import (
    CreateReminderRequest,
    ReminderCreation,
    ReminderDocument,
    ReminderModel,
    ReminderStatus,
    ReminderUpdate,
    StaticReminderPayload,
)
from app.models.scheduler_models import (
    BaseScheduledTask,
    DeactivationReason,
    ScheduleConfig,
    ScheduledTaskStatus,
    TaskExecutionResult,
    TaskOutcome,
    TaskRearm,
)
from app.services.analytics_service import capture
from app.services.scheduler_metrics import ScheduledTaskKind
from app.services.scheduler_service import BaseSchedulerService
from app.utils.cron_utils import get_next_run_time
from app.utils.errors import ReminderNotArmedError, ReminderRingsTwiceError
from app.utils.occurrence import occurrence_stamp
from app.utils.redis_lock import DistributedLock
from app.utils.schedule import InvalidScheduleError, validate_recurring_schedule
from app.utils.timezone import Timezone
from shared.py.analytics import UserId
from shared.py.analytics.catalog.reminders import (
    ReminderCreated,
    ReminderDeleted,
    ReminderPaused,
    ReminderResumed,
    ReminderSnoozed,
    ReminderUpdated,
)
from shared.py.ids import object_id_from
from shared.py.wide_events import log


def _creation_lease(
    user_id: str, payload: StaticReminderPayload, repeat: str | None, scheduled_at: datetime
) -> DistributedLock:
    """Build the cross-replica lease held while one reminder is checked for a twin and inserted."""
    identity = json.dumps([user_id, payload.title, payload.body, repeat, scheduled_at.isoformat()])
    return DistributedLock(
        f"{REMINDER_CREATE_LOCK_PREFIX}{hashlib.sha256(identity.encode()).hexdigest()}",
        lease_seconds=REMINDER_CREATE_LOCK_LEASE_SECONDS,
        acquire_timeout_seconds=REMINDER_CREATE_LOCK_ACQUIRE_TIMEOUT_SECONDS,
        renew_seconds=REMINDER_CREATE_LOCK_RENEW_SECONDS,
        max_hold_seconds=REMINDER_CREATE_LOCK_MAX_HOLD_SECONDS,
    )


class ReminderScheduler(BaseSchedulerService):
    """Manage reminder scheduling and execution."""

    kind = ScheduledTaskKind.REMINDER

    @override
    def get_job_name(self) -> str:
        """Get the ARQ job name for reminder processing."""
        return "process_reminder"

    async def create_reminder(
        self, reminder_data: CreateReminderRequest, user_id: str
    ) -> ReminderCreation:
        """Create and schedule a reminder, or return the user's active one with the same text and schedule.

        A re-asked reminder (a retry, a reply the user never saw) must not fire twice.
        """
        is_recurring = reminder_data.repeat is not None
        now = datetime.now(UTC)
        scheduled_at = reminder_data.scheduled_at
        seconds_until_scheduled = (
            int((scheduled_at - now).total_seconds())
            if scheduled_at and scheduled_at > now
            else None
        )
        log.set(
            reminder={
                "user_id": user_id,
                "scheduled_at": str(reminder_data.scheduled_at),
                "is_recurring": is_recurring,
                "repeat": reminder_data.repeat,
                "seconds_until_scheduled": seconds_until_scheduled,
            }
        )
        # Without an explicit time, compute the first fire in the reminder's own
        # zone so it (and the recurrence, which reads reminder.timezone) fire at
        # the right local hour, not in UTC.
        first_run = reminder_data.scheduled_at
        if first_run is None:
            if not reminder_data.repeat:
                raise ValueError("scheduled_at must be provided or repeat must be specified")
            first_run = get_next_run_time(
                reminder_data.repeat, tz=Timezone.parse_strict(reminder_data.timezone)
            )
        schedule_config = ScheduleConfig(
            repeat=reminder_data.repeat,
            scheduled_at=first_run,
            max_occurrences=reminder_data.max_occurrences,
            stop_after=reminder_data.stop_after,
        )

        # reminder_data.timezone flows through model_dump() onto the persisted
        # ReminderModel.timezone; handle_recurring_task reads it on re-arm.
        reminder_dict = reminder_data.model_dump()
        reminder_dict["scheduled_at"] = first_run
        reminder = ReminderDocument(**reminder_dict, user_id=user_id)

        lease = _creation_lease(user_id, reminder_data.payload, reminder_data.repeat, first_run)
        async with lease.hold() as held:
            if not held:
                raise RuntimeError(
                    "could not take the reminder-creation lease (Redis unavailable or contended)"
                )
            twin = await reminder_repository.find_active_twin(
                user_id, reminder_data.payload, reminder_data.repeat, first_run
            )
            if twin is not None:
                log.set_ns("reminder", deduplicated=True, reminder_id=twin.id)
                reminder_id, created = twin.id, False
            else:
                stored = await reminder_repository.create(reminder)
                reminder_id, created = stored.id, True

        # A twin is re-armed too: the job id dedupes an armed one, and a retry after an
        # unarmed create must not report a reminder that would fire only on the rescan.
        await self._arm(reminder_id, schedule_config)
        if not created:
            return ReminderCreation(reminder_id=reminder_id, created=False)

        log.info(
            "Created and scheduled reminder for",
            reminder_id=reminder_id,
            scheduled_at=first_run,
        )
        capture(UserId(user_id), ReminderCreated(is_recurring=is_recurring))
        return ReminderCreation(reminder_id=reminder_id, created=True)

    async def snooze(
        self, reminder_id: str, notification_id: str, user_id: str
    ) -> ReminderDocument | None:
        """Send a fired reminder again later, once per firing however often it is asked; None when it never fired for the user.

        The later one is a reminder of its own, so a recurring series keeps its schedule.
        """
        reminder = await reminder_repository.get_for_user(reminder_id, user_id)
        if reminder is None:
            return None
        # pragma: no mutate start — a foreign key already ties a reminder's notification to its owner
        fired = await notification_repository.get_for_user(notification_id, user_id)
        # pragma: no mutate end
        if fired is None:
            return None
        details = fired.original_request.details
        if not isinstance(details, ReminderNotification) or details.reminder_id != reminder_id:
            return None
        # Named by the firing, so a retried tap finds the first one's reminder.
        again_id = object_id_from(notification_id, fired.created_at)
        try:
            again = await reminder_repository.create(
                ReminderDocument(
                    id=again_id,
                    user_id=user_id,
                    payload=reminder.payload,
                    scheduled_at=datetime.now(UTC) + REMINDER_SNOOZE,
                    timezone=reminder.timezone,
                    source_conversation_id=reminder.source_conversation_id,
                )
            )
            capture(UserId(user_id), ReminderSnoozed())
        except AlreadyExistsError:
            earlier = await reminder_repository.get_for_user(again_id, user_id)
            if earlier is None or earlier.status is not ReminderStatus.SCHEDULED:
                return earlier
            again = earlier
        # Armed on a retry too, in case the first tap stored it and got no further; its job id dedupes.
        await self._arm(again_id, ScheduleConfig(scheduled_at=again.scheduled_at))
        return again

    async def _arm(self, reminder_id: str, schedule: ScheduleConfig) -> None:
        """Queue the reminder's next fire; raise when it is saved but the queue did not take it."""
        if not await self.schedule_task(reminder_id, schedule):
            raise ReminderNotArmedError(
                message="Reminder saved but its job could not be queued",
                why="the job queue is unavailable",
                fix="retry; the reminder rescan arms a saved reminder within 30 minutes",
                status_code=503,
                meta={"reminder_id": reminder_id},
            )

    async def update_reminder(self, reminder_id: str, update: ReminderUpdate, user_id: str) -> bool:
        """Edit a reminder's fields; True when the user's reminder was found.

        Raises InvalidScheduleError or ReminderRingsTwiceError for a time its recurrence cannot keep.
        """
        current = await reminder_repository.get_for_user(reminder_id, user_id)
        if current is None:
            return False
        self._fit_to_recurrence(current, update)
        updated = await self._apply_update(reminder_id, update, user_id)
        if updated:
            capture(UserId(user_id), ReminderUpdated())
        return updated

    @staticmethod
    def _fit_to_recurrence(current: ReminderDocument, update: ReminderUpdate) -> None:
        """Make a repeating reminder's next fire and its recurrence agree: a new recurrence sets the next fire."""
        repeat, moved_to = update.repeat or current.repeat, update.scheduled_at
        new_repeat = update.repeat is not None and update.repeat != current.repeat
        if repeat is None or (moved_to is None and not new_repeat):
            return
        # A stored schedule can predate the rule, and a move would set it going again.
        validate_recurring_schedule(repeat)
        zone = Timezone.parse_strict(update.timezone or current.timezone)
        if moved_to is None:
            update.scheduled_at = get_next_run_time(repeat, tz=zone)
            return
        old = current.scheduled_at
        if new_repeat or old is None or current.status is not ReminderStatus.SCHEDULED:
            return
        if get_next_run_time(repeat, moved_to, zone) <= old:
            this, following = (
                f"{at.astimezone(zone.tzinfo):%Y-%m-%d %H:%M:%S}"
                for at in (moved_to, get_next_run_time(repeat, old, zone))
            )
            raise ReminderRingsTwiceError(
                message=f"Not moved: it repeats, so it would ring at {this} and again at its usual time",
                fix="To change every run, send repeat alone. To move only this run, set its "
                f"scheduled_at to {following} and create a one-off reminder for {this}.",
                status_code=409,
            )

    async def pause(self, reminder_id: str, user_id: str) -> bool:
        """Pause the user's reminder; True when it was found."""
        paused = await self._apply_update(
            reminder_id, ReminderUpdate(status=ReminderStatus.PAUSED), user_id
        )
        if paused:
            capture(UserId(user_id), ReminderPaused())
        return paused

    @override
    async def cancel_task(self, task_id: str, user_id: str) -> bool:
        """Cancel the user's reminder; True when one was cancelled."""
        cancelled = await super().cancel_task(task_id, user_id)
        if cancelled:
            capture(UserId(user_id), ReminderDeleted())
        return cancelled

    async def _apply_update(self, reminder_id: str, update: ReminderUpdate, user_id: str) -> bool:
        """Update an existing reminder, rescheduling if scheduled_at changed.

        Returns True when a matching reminder was found; an idempotent no-op update
        still succeeds.
        """
        log.set(reminder_id=reminder_id, reminder_user_id=user_id)

        updated = await reminder_repository.update_for_user(reminder_id, user_id, update)
        if updated is None:
            return False

        log.info("Updated reminder", reminder_id=reminder_id)

        # A job is stamped with the time it was armed for and refused at any other, so a
        # moved reminder with no new job would never fire.
        if update.scheduled_at is not None and updated.status == ReminderStatus.SCHEDULED:
            await self.reschedule_task(reminder_id, new_scheduled_at=update.scheduled_at)

        return True

    async def resume(self, reminder: ReminderModel) -> bool:
        """Return a paused reminder to SCHEDULED at its next fire in its own timezone.

        A series whose stop_after or max_occurrences ran out while paused completes
        instead. Raises InvalidScheduleError when its stored schedule breaks the
        rule; only the user can fix that, so it stays paused.
        """
        if not reminder.id:
            raise ValueError("Reminder must have an ID to resume")
        update = ReminderUpdate(status=ReminderStatus.SCHEDULED, pause_reason=None)
        if reminder.repeat:
            validate_recurring_schedule(reminder.repeat)
            next_run = get_next_run_time(
                reminder.repeat, tz=Timezone.parse_strict(reminder.timezone)
            )
            if self._should_continue_recurring(reminder, reminder.occurrence_count, next_run):
                update.scheduled_at = next_run
            else:
                update.status = ReminderStatus.COMPLETED
        elif reminder.scheduled_at is not None:
            # Its job may have fired and been refused while paused; re-arm it (a past time fires now).
            update.scheduled_at = reminder.scheduled_at
        resumed = await self._apply_update(reminder.id, update, reminder.user_id)
        if resumed:
            capture(UserId(reminder.user_id), ReminderResumed())
        return resumed

    async def resume_paused_for(self, user_id: str, reason: DeactivationReason) -> int:
        """Resume every reminder the system paused for reason; return the count resumed.

        One that cannot resume does not stop the rest; their failures are raised
        together at the end. A broken schedule is re-marked INVALID_SCHEDULE so no
        later resume retries it.
        """
        resumed = 0
        failures: list[Exception] = []
        for reminder in await reminder_repository.find_paused_for_reason(user_id, reason):
            try:
                await self.resume(reminder)
            except InvalidScheduleError as e:
                await self.pause_for_reason(reminder, DeactivationReason.INVALID_SCHEDULE)
                log.warning(
                    "Paused reminder kept paused: its schedule breaks the rule",
                    reminder_id=reminder.id,
                    user_id=user_id,
                    schedule_rejection=e.reason.value,
                )
                continue
            except Exception as e:  # the rest of the user's reminders must still resume
                log.warning(
                    "Paused reminder could not resume",
                    reminder_id=reminder.id,
                    user_id=user_id,
                    error=str(e),
                    error_type=type(e).__name__,
                )
                failures.append(e)
                continue
            resumed += 1
        log.set(reminders_resumed=resumed, reminders_resume_reason=reason.value)
        if failures:
            raise ExceptionGroup(f"{len(failures)} paused reminder(s) could not resume", failures)
        return resumed

    async def list_user_reminders(
        self,
        user_id: str,
        status: ReminderStatus | None = None,
        limit: int = 100,
        skip: int = 0,
    ) -> list[ReminderDocument]:
        """List reminders for a user, optionally filtered by status."""
        return await reminder_repository.list_for_user(
            user_id, status=status, limit=limit, skip=skip
        )

    async def get_reminder(self, task_id: str, user_id: str | None = None) -> ReminderModel | None:
        task = await self.get_task(task_id, user_id)
        return task if isinstance(task, ReminderModel) else None

    # Implementation of abstract methods from BaseSchedulerService

    @override
    async def get_task(self, task_id: str, user_id: str | None = None) -> BaseScheduledTask | None:
        """Get a reminder by ID (owner-scoped when user_id is given)."""
        if user_id:
            return await reminder_repository.get_for_user(task_id, user_id)
        return await reminder_repository.get(task_id)

    @override
    async def execute_task(self, task: BaseScheduledTask) -> TaskExecutionResult:
        """Execute a reminder task."""
        try:
            # Import here to avoid circular imports
            # Deferred import: breaks circular import: app.tasks.reminder_tasks reaches back into this service
            from app.tasks.reminder_tasks import (  # noqa: PLC0415 -- deferred
                execute_reminder,
            )

            # Ensure task is a ReminderModel
            if not isinstance(task, ReminderModel):
                return TaskExecutionResult(
                    outcome=TaskOutcome.FAILED, message="Task is not a ReminderModel"
                )

            outcome = await execute_reminder(task)

            return TaskExecutionResult(
                outcome=outcome, message=f"Reminder {task.id}: {outcome.value}"
            )
        except Exception as e:
            return TaskExecutionResult(
                outcome=TaskOutcome.FAILED, message=f"Failed to execute reminder: {e!s}"
            )

    @override
    async def pause_for_reason(self, task: BaseScheduledTask, reason: DeactivationReason) -> None:
        """Pause the reminder with a system reason, so the resume that owns reason can find it."""
        if not task.id:
            raise ValueError("Reminder must have an ID to pause")
        await reminder_repository.set_status(task.id, ReminderStatus.PAUSED, pause_reason=reason)

    @override
    async def find_stale_executing(self, cutoff: datetime) -> list[BaseScheduledTask]:
        """Reminders wedged in EXECUTING since before cutoff."""
        return list(await reminder_repository.find_stale_executing(cutoff))

    @override
    async def claim_task_for_execution(
        self, task_id: str, expected_occurrence: datetime | None = None
    ) -> bool:
        """Claim this reminder for one fire; False if another worker already has it."""
        return await reminder_repository.claim_for_execution(
            task_id, expected_scheduled_at=expected_occurrence
        )

    @override
    def _build_job_args(self, task_id: str, scheduled_at: datetime) -> tuple[object, ...]:
        """Stamp the occurrence this job is armed for, so a stale job can be rejected.

        Carried as a unix int because ARQ args are serialized; the worker turns
        it back into the datetime the claim pins on.
        """
        return (task_id, occurrence_stamp(scheduled_at))

    @override
    async def update_task_status(
        self,
        task_id: str,
        status: ScheduledTaskStatus,
        rearm: TaskRearm | None = None,
        user_id: str | None = None,
    ) -> bool:
        """Update reminder status plus its re-arm fields; a reminder has no next_run or repeat to write."""
        rearm = rearm or TaskRearm()
        scheduled_at = rearm.scheduled_at if isinstance(rearm.scheduled_at, datetime) else None
        return await reminder_repository.set_status(
            task_id,
            status,
            user_id=user_id,
            occurrence_count=rearm.occurrence_count,
            scheduled_at=scheduled_at,
        )

    @override
    async def get_pending_task(self, current_time: datetime) -> list[BaseScheduledTask]:
        """Reminders that are scheduled and due (scheduled_at <= now).

        The due-scan lives on the repository (find_pending_before) with the same
        inclusive bound the workflow scan uses, so the two can't diverge.
        """
        pending: list[BaseScheduledTask] = []
        pending.extend(await reminder_repository.find_pending_before(current_time))
        return pending


reminder_scheduler = ReminderScheduler()
