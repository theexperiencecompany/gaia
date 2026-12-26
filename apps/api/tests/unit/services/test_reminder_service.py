"""Unit tests for reminder scheduler service."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
import time_machine

from app.constants.reminders import (
    REMINDER_CREATE_LOCK_ACQUIRE_TIMEOUT_SECONDS,
    REMINDER_CREATE_LOCK_LEASE_SECONDS,
    REMINDER_CREATE_LOCK_PREFIX,
)
from app.db.redis import redis_cache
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
    ScheduledTaskStatus,
    TaskExecutionResult,
    TaskOutcome,
    TaskRearm,
)
from app.services.reminder_service import ReminderScheduler
from app.utils import errors
from app.utils.errors import ReminderNotArmedError
from app.utils.schedule import InvalidScheduleError
from app.utils.timezone import Timezone
from shared.py.analytics import UserId
from shared.py.analytics.catalog.reminders import (
    ReminderCreated,
    ReminderDeleted,
    ReminderPaused,
    ReminderResumed,
    ReminderUpdated,
)
from shared.py.ids import new_object_id

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

FAKE_USER_ID = "507f1f77bcf86cd799439011"


@pytest.fixture
def mock_repo():
    """Patch the reminder_repository seam; query and update details are proven in tests/contracts/test_reminders_repository.py."""
    with (
        patch(
            "app.services.reminder_service.reminder_repository.create", new_callable=AsyncMock
        ) as m_create,
        patch(
            "app.services.reminder_service.reminder_repository.update_for_user",
            new_callable=AsyncMock,
        ) as m_update,
        patch(
            "app.services.reminder_service.reminder_repository.list_for_user",
            new_callable=AsyncMock,
        ) as m_list,
        patch(
            "app.services.reminder_service.reminder_repository.get", new_callable=AsyncMock
        ) as m_get,
        patch(
            "app.services.reminder_service.reminder_repository.get_for_user",
            new_callable=AsyncMock,
        ) as m_get_for_user,
        patch(
            "app.services.reminder_service.reminder_repository.set_status", new_callable=AsyncMock
        ) as m_set_status,
        patch(
            "app.services.reminder_service.reminder_repository.find_paused_for_reason",
            new_callable=AsyncMock,
        ) as m_find_paused,
        patch(
            "app.services.reminder_service.reminder_repository.find_active_twin",
            new_callable=AsyncMock,
            return_value=None,
        ) as m_find_twin,
    ):
        yield SimpleNamespace(
            find_active_twin=m_find_twin,
            find_paused_for_reason=m_find_paused,
            create=m_create,
            update_for_user=m_update,
            list_for_user=m_list,
            get=m_get,
            get_for_user=m_get_for_user,
            set_status=m_set_status,
        )


def _reminder_document(**overrides) -> ReminderDocument:
    data = {
        "id": new_object_id(),
        "user_id": FAKE_USER_ID,
        "payload": StaticReminderPayload(title="Test Reminder", body="Don't forget!"),
        "scheduled_at": datetime.now(UTC) + timedelta(hours=1),
        "status": ScheduledTaskStatus.SCHEDULED,
    }
    return ReminderDocument.model_validate({**data, **overrides})


@pytest.fixture
def mock_scheduler_base():
    """Patch BaseSchedulerService.schedule_task and reschedule_task."""
    with (
        patch.object(ReminderScheduler, "schedule_task", new_callable=AsyncMock) as m_schedule,
        patch.object(ReminderScheduler, "reschedule_task", new_callable=AsyncMock) as m_reschedule,
    ):
        yield m_schedule, m_reschedule


@pytest.fixture
def scheduler():
    with patch("app.services.reminder_service.BaseSchedulerService.__init__"):
        s = ReminderScheduler.__new__(ReminderScheduler)
        s.arq_pool = None
        return s


@pytest.fixture
def future_time():
    return datetime.now(UTC) + timedelta(hours=1)


@pytest.fixture
def sample_payload():
    return StaticReminderPayload(title="Test Reminder", body="Don't forget!")


@pytest.fixture
def sample_reminder_doc(future_time, sample_payload):
    oid = new_object_id()
    return {
        "id": str(oid),
        "user_id": FAKE_USER_ID,
        "payload": sample_payload.model_dump(),
        "repeat": None,
        "scheduled_at": future_time,
        "status": ScheduledTaskStatus.SCHEDULED,
        "occurrence_count": 0,
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    }


# ---------------------------------------------------------------------------
# create_reminder
# ---------------------------------------------------------------------------


class TestCreateReminder:
    @pytest.fixture(autouse=True)
    def creation_lease(self) -> Iterator[MagicMock]:
        """Grant the creation lease; its Redis semantics are proven in tests/contracts."""
        lock = MagicMock(acquire=AsyncMock(return_value=True), release=AsyncMock())
        client = MagicMock()
        client.lock.return_value = lock
        with patch.object(redis_cache, "redis", client):
            yield lock

    async def test_creates_one_time_reminder(
        self, scheduler, mock_repo, mock_scheduler_base, future_time, sample_payload
    ):
        m_schedule, _m_reschedule = mock_scheduler_base
        oid = new_object_id()
        mock_repo.create.return_value = _reminder_document(id=oid)

        request = CreateReminderRequest(payload=sample_payload, scheduled_at=future_time)

        creation = await scheduler.create_reminder(request, FAKE_USER_ID)

        assert creation == ReminderCreation(reminder_id=oid, created=True)
        mock_repo.create.assert_awaited_once()
        m_schedule.assert_called_once()

    async def test_a_reminder_whose_job_was_not_armed_fails_loud(
        self, scheduler, mock_repo, mock_scheduler_base, future_time, sample_payload
    ):
        m_schedule, _m_reschedule = mock_scheduler_base
        m_schedule.return_value = False
        stored = _reminder_document()
        mock_repo.create.return_value = stored

        with (
            patch("app.services.reminder_service.capture") as capture_event,
            pytest.raises(ReminderNotArmedError) as refused,
        ):
            await scheduler.create_reminder(
                CreateReminderRequest(payload=sample_payload, scheduled_at=future_time),
                FAKE_USER_ID,
            )

        capture_event.assert_not_called()
        assert refused.value == ReminderNotArmedError(
            message="Reminder saved but its job could not be queued",
            why="the job queue is unavailable",
            fix="retry; the reminder rescan arms a saved reminder within 30 minutes",
            status_code=503,
            meta={"reminder_id": stored.id},
        )

    async def test_creates_recurring_reminder_with_cron(
        self, scheduler, mock_repo, mock_scheduler_base, future_time, sample_payload
    ):
        oid = new_object_id()
        mock_repo.create.return_value = _reminder_document(id=oid)

        request = CreateReminderRequest(
            payload=sample_payload,
            scheduled_at=future_time,
            repeat="0 9 * * *",
        )

        creation = await scheduler.create_reminder(request, FAKE_USER_ID)

        assert creation == ReminderCreation(reminder_id=oid, created=True)

    async def test_recurring_reminder_persists_timezone(
        self, scheduler, mock_repo, mock_scheduler_base, future_time, sample_payload
    ):
        """The schedule timezone is persisted so handle_recurring_task computes the next occurrence in that zone, not UTC."""
        mock_repo.create.return_value = _reminder_document()
        request = CreateReminderRequest(
            payload=sample_payload,
            scheduled_at=future_time,
            repeat="0 9 * * *",
            timezone="Asia/Kolkata",
        )

        await scheduler.create_reminder(request, FAKE_USER_ID)

        # The document handed to the repository carries the schedule timezone.
        persisted = mock_repo.create.call_args.args[0]
        assert persisted.timezone == "Asia/Kolkata"

    async def test_reminder_without_timezone_has_null_timezone(
        self, scheduler, mock_repo, mock_scheduler_base, future_time, sample_payload
    ):
        """No timezone on the request => None persisted => recurrence stays UTC."""
        mock_repo.create.return_value = _reminder_document()
        request = CreateReminderRequest(
            payload=sample_payload,
            scheduled_at=future_time,
            repeat="0 9 * * *",
        )

        await scheduler.create_reminder(request, FAKE_USER_ID)

        persisted = mock_repo.create.call_args.args[0]
        assert persisted.timezone is None

    @pytest.mark.regression
    async def test_a_reminder_without_an_end_date_never_stops_on_its_own(
        self, scheduler, mock_repo, mock_scheduler_base, sample_payload
    ):
        """Regression: a 180-day default ended every reminder in silence, a yearly one after its first fire."""
        m_schedule, _ = mock_scheduler_base
        mock_repo.create.return_value = _reminder_document()
        request = CreateReminderRequest(
            payload=sample_payload,
            scheduled_at=datetime.now(UTC) + timedelta(days=300),
            repeat="0 9 1 8 *",
        )

        await scheduler.create_reminder(request, FAKE_USER_ID)

        stored = mock_repo.create.call_args.args[0]
        assert stored.stop_after is None
        assert m_schedule.call_args.args[1].stop_after is None
        next_year = datetime.now(UTC) + timedelta(days=665)
        assert scheduler._should_continue_recurring(stored, 1, next_year)

    async def test_explicit_stop_after_is_kept(
        self, scheduler, mock_repo, mock_scheduler_base, future_time, sample_payload
    ):
        m_schedule, _ = mock_scheduler_base
        mock_repo.create.return_value = _reminder_document()
        stop_after = future_time + timedelta(days=3)
        request = CreateReminderRequest(
            payload=sample_payload,
            scheduled_at=future_time,
            repeat="0 9 * * *",
            stop_after=stop_after,
        )

        await scheduler.create_reminder(request, FAKE_USER_ID)

        assert mock_repo.create.call_args.args[0].stop_after == stop_after
        assert m_schedule.call_args.args[1].stop_after == stop_after

    async def test_raises_when_no_scheduled_at_and_no_repeat(
        self, scheduler, mock_repo, mock_scheduler_base, sample_payload
    ):
        """When scheduled_at is None and no repeat pattern, should raise ValueError."""
        request = MagicMock(spec=CreateReminderRequest)
        request.scheduled_at = None
        request.repeat = None
        request.max_occurrences = None
        request.stop_after = None
        request.timezone = None
        request.model_dump.return_value = {
            "payload": {"title": "Test", "body": "Body"},
            "scheduled_at": None,
            "repeat": None,
        }

        with pytest.raises(
            ValueError, match="^scheduled_at must be provided or repeat must be specified$"
        ):
            await scheduler.create_reminder(request, FAKE_USER_ID)
        mock_repo.create.assert_not_awaited()

    async def test_uses_cron_for_scheduled_at_when_only_repeat_given(
        self, scheduler, mock_repo, mock_scheduler_base, sample_payload
    ):
        oid = new_object_id()
        mock_repo.create.return_value = _reminder_document(id=oid)

        future = datetime.now(UTC) + timedelta(hours=2)
        request = CreateReminderRequest(payload=sample_payload, repeat="0 9 * * *")
        with patch("app.services.reminder_service.get_next_run_time", return_value=future):
            creation = await scheduler.create_reminder(request, FAKE_USER_ID)

        assert mock_repo.create.await_args.args[0].scheduled_at == future
        assert creation == ReminderCreation(reminder_id=oid, created=True)


# ---------------------------------------------------------------------------
# update_reminder
# ---------------------------------------------------------------------------


class TestCreateReminderIsIdempotent:
    @pytest.fixture
    def redis_client(self) -> Iterator[MagicMock]:
        lock = MagicMock(acquire=AsyncMock(return_value=True), release=AsyncMock())
        client = MagicMock()
        client.lock.return_value = lock
        with patch.object(redis_cache, "redis", client):
            yield client

    @staticmethod
    def _recurring(payload: StaticReminderPayload) -> CreateReminderRequest:
        return CreateReminderRequest(payload=payload, repeat="0 9 * * *", timezone="Asia/Kolkata")

    async def test_an_active_twin_is_returned_and_its_job_re_armed(
        self, scheduler, mock_repo, mock_scheduler_base, redis_client, sample_payload
    ):
        m_schedule, _ = mock_scheduler_base
        first_run = datetime(2099, 1, 1, 3, 30, tzinfo=UTC)
        twin = _reminder_document()
        mock_repo.find_active_twin.return_value = twin

        with (
            patch(
                "app.services.reminder_service.get_next_run_time", return_value=first_run
            ) as next_run,
            patch("app.services.reminder_service.log.set_ns") as set_ns,
        ):
            creation = await scheduler.create_reminder(
                self._recurring(sample_payload), FAKE_USER_ID
            )

        assert creation == ReminderCreation(reminder_id=twin.id, created=False)
        next_run.assert_called_once_with("0 9 * * *", tz=Timezone.parse("Asia/Kolkata"))
        mock_repo.find_active_twin.assert_awaited_once_with(
            FAKE_USER_ID, sample_payload, "0 9 * * *", first_run
        )
        set_ns.assert_called_once_with("reminder", deduplicated=True, reminder_id=twin.id)
        mock_repo.create.assert_not_awaited()
        m_schedule.assert_awaited_once()
        assert m_schedule.await_args.args[0] == twin.id

    async def test_a_retry_that_finds_an_unarmed_twin_fails_loud_instead_of_reporting_it_set(
        self, scheduler, mock_repo, mock_scheduler_base, redis_client, sample_payload
    ):
        m_schedule, _ = mock_scheduler_base
        m_schedule.return_value = False
        mock_repo.find_active_twin.return_value = _reminder_document()

        with pytest.raises(ReminderNotArmedError):
            await scheduler.create_reminder(self._recurring(sample_payload), FAKE_USER_ID)

    async def test_the_lease_is_bounded_and_named_by_user_text_and_schedule(
        self, scheduler, mock_repo, mock_scheduler_base, redis_client, future_time, sample_payload
    ):
        mock_repo.create.return_value = _reminder_document()

        async def lease_name(user_id: str, title: str, repeat: str | None = None) -> str:
            redis_client.lock.reset_mock()
            payload = StaticReminderPayload(title=title, body=sample_payload.body)
            request = CreateReminderRequest(
                payload=payload, scheduled_at=future_time, repeat=repeat
            )
            await scheduler.create_reminder(request, user_id)
            (name,), kwargs = redis_client.lock.call_args
            assert kwargs == {
                "timeout": REMINDER_CREATE_LOCK_LEASE_SECONDS,
                "blocking_timeout": REMINDER_CREATE_LOCK_ACQUIRE_TIMEOUT_SECONDS,
                "thread_local": False,
            }
            return name

        same = await lease_name(FAKE_USER_ID, "Water")
        assert same.startswith(REMINDER_CREATE_LOCK_PREFIX)
        assert await lease_name(FAKE_USER_ID, "Water") == same
        assert await lease_name(FAKE_USER_ID, "Stretch") != same
        assert await lease_name(new_object_id(), "Water") != same
        assert await lease_name(FAKE_USER_ID, "Water", repeat="0 9 * * *") != same

    async def test_no_lease_fails_loud_instead_of_risking_a_twin(
        self, scheduler, mock_repo, mock_scheduler_base, redis_client, future_time, sample_payload
    ):
        redis_client.lock.return_value.acquire.return_value = False
        request = CreateReminderRequest(payload=sample_payload, scheduled_at=future_time)

        with pytest.raises(
            RuntimeError,
            match=r"^could not take the reminder-creation lease \(Redis unavailable or contended\)$",
        ):
            await scheduler.create_reminder(request, FAKE_USER_ID)

        mock_repo.create.assert_not_awaited()


class TestUpdateReminder:
    @pytest.fixture(autouse=True)
    def stored(self, mock_repo) -> None:
        mock_repo.get_for_user.return_value = _reminder_document()

    async def test_updates_reminder_successfully(self, scheduler, mock_repo, mock_scheduler_base):
        mock_repo.update_for_user.return_value = _reminder_document()

        result = await scheduler.update_reminder(
            new_object_id(), ReminderUpdate(status=ReminderStatus.SCHEDULED), FAKE_USER_ID
        )

        assert result is True

    async def test_returns_false_when_not_found(self, scheduler, mock_repo, mock_scheduler_base):
        mock_repo.get_for_user.return_value = None
        reminder_id = new_object_id()

        result = await scheduler.update_reminder(
            reminder_id, ReminderUpdate(status=ReminderStatus.COMPLETED), FAKE_USER_ID
        )

        assert result is False
        mock_repo.get_for_user.assert_awaited_once_with(reminder_id, FAKE_USER_ID)
        mock_repo.update_for_user.assert_not_awaited()

    async def test_reschedules_when_scheduled_at_and_status_updated(
        self, scheduler, mock_repo, mock_scheduler_base
    ):
        _, m_reschedule = mock_scheduler_base
        mock_repo.update_for_user.return_value = _reminder_document()

        future = datetime.now(UTC) + timedelta(hours=2)
        update = ReminderUpdate(scheduled_at=future, status=ReminderStatus.SCHEDULED)

        result = await scheduler.update_reminder(new_object_id(), update, FAKE_USER_ID)

        assert result is True
        m_reschedule.assert_called_once()

    @pytest.mark.regression
    async def test_moving_only_the_time_arms_it_for_the_new_one(
        self, scheduler, mock_repo, mock_scheduler_base
    ):
        """The job armed for the old time refuses to fire at any other, so nothing fired at all."""
        _, m_reschedule = mock_scheduler_base
        mock_repo.update_for_user.return_value = _reminder_document()
        moved_to = datetime.now(UTC) + timedelta(hours=2)
        reminder_id = new_object_id()

        await scheduler.update_reminder(
            reminder_id, ReminderUpdate(scheduled_at=moved_to), FAKE_USER_ID
        )

        m_reschedule.assert_called_once_with(reminder_id, new_scheduled_at=moved_to)

    async def test_a_paused_reminder_given_a_time_stays_paused(
        self, scheduler, mock_repo, mock_scheduler_base
    ):
        _, m_reschedule = mock_scheduler_base
        mock_repo.update_for_user.return_value = _reminder_document(status=ReminderStatus.PAUSED)

        await scheduler.update_reminder(
            new_object_id(),
            ReminderUpdate(scheduled_at=datetime.now(UTC) + timedelta(hours=2)),
            FAKE_USER_ID,
        )

        m_reschedule.assert_not_called()

    async def test_delegates_with_owner_and_typed_update(
        self, scheduler, mock_repo, mock_scheduler_base
    ):
        mock_repo.update_for_user.return_value = _reminder_document()

        oid = new_object_id()
        await scheduler.update_reminder(
            oid, ReminderUpdate(status=ReminderStatus.SCHEDULED), FAKE_USER_ID
        )

        args = mock_repo.update_for_user.call_args.args
        assert args[0] == oid and args[1] == FAKE_USER_ID
        assert args[2].status == ReminderStatus.SCHEDULED  # ReminderUpdate


class TestMovingARepeatingReminder:
    """09:00 every day in Kolkata, next due today at 03:30 UTC."""

    DAILY = "0 9 * * *"
    DUE = datetime(2027, 1, 4, 3, 30, tzinfo=UTC)

    @pytest.fixture(autouse=True)
    def before_it_is_due(self) -> Iterator[None]:
        with time_machine.travel(self.DUE - timedelta(hours=2, minutes=30), tick=False):
            yield

    async def _update(
        self, scheduler, mock_repo, update: ReminderUpdate, **stored: object
    ) -> ReminderUpdate:
        """Apply update to the stored reminder; return what was saved."""
        mock_repo.get_for_user.return_value = _reminder_document(
            **{"repeat": self.DAILY, "timezone": "Asia/Kolkata", "scheduled_at": self.DUE, **stored}
        )
        await scheduler.update_reminder(new_object_id(), update, FAKE_USER_ID)
        saved: ReminderUpdate = mock_repo.update_for_user.call_args.args[2]
        return saved

    @pytest.mark.regression
    async def test_one_run_moved_earlier_would_ring_twice_so_it_is_refused(
        self, scheduler, mock_repo, mock_scheduler_base
    ) -> None:
        """Moved from 9 to 8, it rang at 8 and again at 9."""
        with pytest.raises(errors.ReminderRingsTwiceError) as refused:
            await self._update(
                scheduler, mock_repo, ReminderUpdate(scheduled_at=self.DUE - timedelta(hours=1))
            )

        assert refused.value.status_code == 409
        assert refused.value.message == (
            "Not moved: it repeats, so it would ring at 2027-01-04 08:00:00 "
            "and again at its usual time"
        )
        assert refused.value.fix == (
            "To change every run, send repeat alone. To move only this run, set its scheduled_at "
            "to 2027-01-05 09:00:00 and create a one-off reminder for 2027-01-04 08:00:00."
        )
        mock_repo.update_for_user.assert_not_awaited()

    @pytest.mark.parametrize(
        ("moved_to", "stored"),
        [
            (DUE + timedelta(hours=8), {}),
            (DUE + timedelta(hours=1), {"scheduled_at": DUE + timedelta(hours=8)}),
            (DUE - timedelta(hours=1), {"status": ReminderStatus.PAUSED}),
            (DUE - timedelta(hours=1), {"repeat": None}),
            (DUE - timedelta(hours=1), {"scheduled_at": None}),
        ],
        ids=["later", "back-but-past-its-usual-time", "not-armed", "a-one-off", "never-set"],
    )
    async def test_a_move_that_rings_once_is_saved_as_asked(
        self, scheduler, mock_repo, mock_scheduler_base, moved_to: datetime, stored: dict
    ) -> None:
        saved = await self._update(
            scheduler, mock_repo, ReminderUpdate(scheduled_at=moved_to), **stored
        )
        assert saved.model_dump(exclude_unset=True) == {"scheduled_at": moved_to}

    @pytest.mark.regression
    async def test_a_new_recurrence_sets_the_next_fire_too(
        self, scheduler, mock_repo, mock_scheduler_base
    ) -> None:
        """Changed from 9 to 18 every day, it still rang once more at 9."""
        saved = await self._update(scheduler, mock_repo, ReminderUpdate(repeat="0 18 * * *"))
        assert saved.scheduled_at == datetime(2027, 1, 4, 12, 30, tzinfo=UTC)

    async def test_a_new_recurrence_and_time_are_both_kept(
        self, scheduler, mock_repo, mock_scheduler_base
    ) -> None:
        first = self.DUE - timedelta(hours=2)
        update = ReminderUpdate(repeat="0 8 * * *", scheduled_at=first)
        assert (await self._update(scheduler, mock_repo, update)).scheduled_at == first

    async def test_a_recurrence_read_in_the_zone_it_is_given(
        self, scheduler, mock_repo, mock_scheduler_base
    ) -> None:
        update = ReminderUpdate(repeat="0 18 * * *", timezone="UTC")
        saved = await self._update(scheduler, mock_repo, update)
        assert saved.scheduled_at == datetime(2027, 1, 4, 18, 0, tzinfo=UTC)

    @pytest.mark.parametrize("update", [{"repeat": DAILY}, {"max_occurrences": 3}])
    async def test_an_edit_that_changes_no_time_leaves_the_next_fire_alone(
        self, scheduler, mock_repo, mock_scheduler_base, update: dict
    ) -> None:
        saved = await self._update(scheduler, mock_repo, ReminderUpdate(**update))
        assert saved.model_dump(exclude_unset=True) == update

    @pytest.mark.regression
    async def test_a_move_never_restarts_a_schedule_that_breaks_the_rule(
        self, scheduler, mock_repo, mock_scheduler_base
    ) -> None:
        """Paused for firing every minute, it was set going again by being given a time."""
        with pytest.raises(InvalidScheduleError):
            await self._update(
                scheduler,
                mock_repo,
                ReminderUpdate(scheduled_at=self.DUE, status=ReminderStatus.SCHEDULED),
                repeat="* * * * *",
                status=ReminderStatus.PAUSED,
            )
        mock_repo.update_for_user.assert_not_awaited()


# ---------------------------------------------------------------------------
# list_user_reminders
# ---------------------------------------------------------------------------


class TestListUserReminders:
    async def test_lists_all_reminders_for_user(self, scheduler, mock_repo):
        mock_repo.list_for_user.return_value = [_reminder_document()]

        result = await scheduler.list_user_reminders(FAKE_USER_ID)

        assert len(result) == 1
        assert isinstance(result[0], ReminderModel)

    async def test_delegates_status_skip_and_limit(self, scheduler, mock_repo):
        mock_repo.list_for_user.return_value = []

        await scheduler.list_user_reminders(
            FAKE_USER_ID, status=ReminderStatus.SCHEDULED, limit=10, skip=5
        )

        kwargs = mock_repo.list_for_user.call_args.kwargs
        assert mock_repo.list_for_user.call_args.args[0] == FAKE_USER_ID
        assert kwargs == {"status": ReminderStatus.SCHEDULED, "limit": 10, "skip": 5}

    async def test_returns_empty_list_when_no_reminders(self, scheduler, mock_repo):
        mock_repo.list_for_user.return_value = []

        result = await scheduler.list_user_reminders(FAKE_USER_ID)

        assert result == []


# ---------------------------------------------------------------------------
# get_reminder / get_task
# ---------------------------------------------------------------------------


class TestGetReminder:
    async def test_get_task_without_user_uses_global_get(self, scheduler, mock_repo):
        doc = _reminder_document()
        mock_repo.get.return_value = doc

        result = await scheduler.get_task(doc.id)

        assert isinstance(result, ReminderModel)
        mock_repo.get.assert_awaited_once_with(doc.id)
        mock_repo.get_for_user.assert_not_awaited()

    async def test_get_task_returns_none_when_not_found(self, scheduler, mock_repo):
        mock_repo.get.return_value = None

        result = await scheduler.get_task(new_object_id())

        assert result is None

    async def test_get_task_with_user_id_uses_owner_scoped_get(self, scheduler, mock_repo):
        mock_repo.get_for_user.return_value = None

        oid = new_object_id()
        await scheduler.get_task(oid, user_id=FAKE_USER_ID)

        mock_repo.get_for_user.assert_awaited_once_with(oid, FAKE_USER_ID)
        mock_repo.get.assert_not_awaited()

    async def test_get_reminder_returns_none_for_non_reminder(self, scheduler):
        """get_reminder returns None when get_task returns a non-ReminderModel."""
        with patch.object(scheduler, "get_task", new_callable=AsyncMock) as m:
            m.return_value = "not a ReminderModel"
            result = await scheduler.get_reminder(new_object_id())

        assert result is None

    async def test_get_reminder_returns_model_when_valid(self, scheduler):
        reminder = _reminder_document()
        with patch.object(scheduler, "get_task", new_callable=AsyncMock) as m:
            m.return_value = reminder
            result = await scheduler.get_reminder(new_object_id())

        assert result is reminder


# ---------------------------------------------------------------------------
# execute_task
# ---------------------------------------------------------------------------


class TestExecuteTask:
    async def test_executes_reminder_successfully(self, scheduler, sample_reminder_doc):
        reminder = ReminderModel(**sample_reminder_doc)

        with patch(
            "app.tasks.reminder_tasks.execute_reminder",
            new_callable=AsyncMock,
            return_value=TaskOutcome.EXECUTED,
        ):
            result = await scheduler.execute_task(reminder)

        assert isinstance(result, TaskExecutionResult)
        assert result.success is True

    async def test_a_blocked_reminder_reports_the_block_not_a_success(
        self, scheduler, sample_reminder_doc
    ):
        reminder = ReminderModel(**sample_reminder_doc)

        with patch(
            "app.tasks.reminder_tasks.execute_reminder",
            new_callable=AsyncMock,
            return_value=TaskOutcome.ENTITLEMENT_BLOCKED,
        ):
            result = await scheduler.execute_task(reminder)

        assert result.outcome is TaskOutcome.ENTITLEMENT_BLOCKED
        assert result.success is False

    async def test_returns_failure_for_non_reminder_task(self, scheduler):
        mock_task = MagicMock(spec=BaseScheduledTask)
        mock_task.__class__ = BaseScheduledTask

        result = await scheduler.execute_task(mock_task)

        assert result == TaskExecutionResult(
            outcome=TaskOutcome.FAILED, message="Task is not a ReminderModel"
        )

    async def test_returns_failure_on_execution_error(self, scheduler, sample_reminder_doc):
        reminder = ReminderModel(**sample_reminder_doc)

        with patch(
            "app.tasks.reminder_tasks.execute_reminder",
            new_callable=AsyncMock,
            side_effect=Exception("agent crashed"),
        ):
            result = await scheduler.execute_task(reminder)

        assert result.success is False
        assert "agent crashed" in (result.message or "")


# ---------------------------------------------------------------------------
# update_task_status
# ---------------------------------------------------------------------------


class TestUpdateTaskStatus:
    async def test_threads_status_and_rearm_fields(self, scheduler, mock_repo):
        mock_repo.set_status.return_value = True

        oid = new_object_id()
        result = await scheduler.update_task_status(
            oid, ScheduledTaskStatus.COMPLETED, TaskRearm(occurrence_count=5)
        )

        assert result is True
        kwargs = mock_repo.set_status.call_args.kwargs
        assert mock_repo.set_status.call_args.args == (oid, ScheduledTaskStatus.COMPLETED)
        assert kwargs["occurrence_count"] == 5

    async def test_a_rearm_time_is_written_as_the_next_fire(
        self, scheduler, mock_repo, future_time
    ):
        await scheduler.update_task_status(
            "rem-1", ScheduledTaskStatus.SCHEDULED, TaskRearm(scheduled_at=future_time)
        )

        assert mock_repo.set_status.call_args.kwargs["scheduled_at"] == future_time

    async def test_no_extra_data_passes_none(self, scheduler, mock_repo):
        mock_repo.set_status.return_value = True

        await scheduler.update_task_status(new_object_id(), ScheduledTaskStatus.EXECUTING)

        kwargs = mock_repo.set_status.call_args.kwargs
        assert kwargs["occurrence_count"] is None and kwargs["scheduled_at"] is None

    async def test_returns_false_when_not_matched(self, scheduler, mock_repo):
        mock_repo.set_status.return_value = False

        result = await scheduler.update_task_status(new_object_id(), ScheduledTaskStatus.FAILED)

        assert result is False

    async def test_passes_user_id_guard_when_provided(self, scheduler, mock_repo):
        mock_repo.set_status.return_value = True

        oid = new_object_id()
        await scheduler.update_task_status(oid, ScheduledTaskStatus.CANCELLED, user_id=FAKE_USER_ID)

        assert mock_repo.set_status.call_args.kwargs["user_id"] == FAKE_USER_ID


# ---------------------------------------------------------------------------
# resume / resume_paused_for
# ---------------------------------------------------------------------------


class TestResume:
    @time_machine.travel(datetime(2026, 10, 8, 12, 0, tzinfo=UTC), tick=False)
    async def test_a_recurring_reminder_resumes_at_its_next_fire_in_its_own_zone(
        self, scheduler, mock_repo, mock_scheduler_base
    ):
        reminder = _reminder_document(
            status=ScheduledTaskStatus.PAUSED,
            repeat="0 9 * * *",
            timezone="Asia/Kolkata",
            pause_reason=DeactivationReason.SUBSCRIPTION_LAPSED,
        )
        mock_repo.update_for_user.return_value = _reminder_document(id=reminder.id)

        assert await scheduler.resume(reminder) is True

        update = mock_repo.update_for_user.call_args.args[2]
        next_fire = datetime(2026, 10, 9, 3, 30, tzinfo=UTC)
        assert mock_repo.update_for_user.call_args.args[:2] == (reminder.id, FAKE_USER_ID)
        assert update.status is ScheduledTaskStatus.SCHEDULED
        assert update.scheduled_at == next_fire
        assert "pause_reason" in update.model_fields_set and update.pause_reason is None
        mock_scheduler_base[1].assert_awaited_once_with(reminder.id, new_scheduled_at=next_fire)

    @time_machine.travel(datetime(2026, 10, 8, 12, 0, tzinfo=UTC), tick=False)
    async def test_a_one_shot_reminder_whose_job_fired_while_paused_is_rearmed(
        self, scheduler, mock_repo, mock_scheduler_base
    ):
        due_while_paused = datetime(2026, 10, 8, 9, 0, tzinfo=UTC)
        reminder = _reminder_document(
            status=ScheduledTaskStatus.PAUSED, scheduled_at=due_while_paused
        )
        mock_repo.update_for_user.return_value = _reminder_document(id=reminder.id)

        assert await scheduler.resume(reminder) is True

        update = mock_repo.update_for_user.call_args.args[2]
        assert update.status is ScheduledTaskStatus.SCHEDULED
        assert update.scheduled_at == due_while_paused
        mock_scheduler_base[1].assert_awaited_once_with(
            reminder.id, new_scheduled_at=due_while_paused
        )

    async def test_a_broken_schedule_is_refused_and_left_paused(self, scheduler, mock_repo):
        reminder = _reminder_document(status=ScheduledTaskStatus.PAUSED, repeat="* * * * *")

        with pytest.raises(InvalidScheduleError):
            await scheduler.resume(reminder)

        mock_repo.update_for_user.assert_not_awaited()

    async def test_a_reminder_with_no_id_cannot_resume(self, scheduler):
        with pytest.raises(ValueError, match="^Reminder must have an ID to resume$"):
            await scheduler.resume(_reminder_document().model_copy(update={"id": None}))

    async def test_a_reminder_with_no_id_cannot_pause(self, scheduler):
        with pytest.raises(ValueError, match="^Reminder must have an ID to pause$"):
            await scheduler.pause_for_reason(
                _reminder_document().model_copy(update={"id": None}),
                DeactivationReason.SUBSCRIPTION_LAPSED,
            )

    async def test_activation_resumes_only_the_reminders_paused_for_the_subscription(
        self, scheduler, mock_repo, mock_scheduler_base
    ):
        good = _reminder_document(status=ScheduledTaskStatus.PAUSED, repeat="0 9 * * *")
        also_good = _reminder_document(status=ScheduledTaskStatus.PAUSED, repeat="30 8 * * *")
        broken = _reminder_document(status=ScheduledTaskStatus.PAUSED, repeat="* * * * *")
        mock_repo.find_paused_for_reason.return_value = [broken, good, also_good]
        mock_repo.update_for_user.return_value = good

        with patch("app.services.reminder_service.log") as log:
            resumed = await scheduler.resume_paused_for(
                FAKE_USER_ID, DeactivationReason.SUBSCRIPTION_LAPSED
            )

        assert resumed == 2
        log.warning.assert_called_once_with(
            "Paused reminder kept paused: its schedule breaks the rule",
            reminder_id=broken.id,
            user_id=FAKE_USER_ID,
            schedule_rejection="too_frequent",
        )
        assert log.set.call_args_list[-1] == call(
            reminders_resumed=2, reminders_resume_reason="subscription_lapsed"
        )
        mock_repo.find_paused_for_reason.assert_awaited_once_with(
            FAKE_USER_ID, DeactivationReason.SUBSCRIPTION_LAPSED
        )
        assert [c.args[0] for c in mock_repo.update_for_user.call_args_list] == [
            good.id,
            also_good.id,
        ]
        # The broken one is re-marked so no later resume keeps retrying it.
        mock_repo.set_status.assert_awaited_once_with(
            broken.id,
            ScheduledTaskStatus.PAUSED,
            pause_reason=DeactivationReason.INVALID_SCHEDULE,
        )

    @pytest.mark.parametrize(
        "limits",
        [
            {"stop_after": datetime(2026, 10, 1, tzinfo=UTC)},
            {"max_occurrences": 3, "occurrence_count": 3},
        ],
        ids=["stop_after-passed", "max-occurrences-reached"],
    )
    @time_machine.travel(datetime(2026, 10, 8, 12, 0, tzinfo=UTC), tick=False)
    async def test_a_series_that_ended_while_paused_completes_instead_of_firing_again(
        self, scheduler, mock_repo, mock_scheduler_base, limits
    ):
        reminder = _reminder_document(
            status=ScheduledTaskStatus.PAUSED,
            repeat="0 9 * * *",
            pause_reason=DeactivationReason.SUBSCRIPTION_LAPSED,
            **limits,
        )
        mock_repo.update_for_user.return_value = _reminder_document(id=reminder.id)

        assert await scheduler.resume(reminder) is True

        update = mock_repo.update_for_user.call_args.args[2]
        assert update.status is ScheduledTaskStatus.COMPLETED
        assert "pause_reason" in update.model_fields_set and update.pause_reason is None
        assert "scheduled_at" not in update.model_fields_set
        mock_scheduler_base[1].assert_not_awaited()

    async def test_one_reminder_that_cannot_resume_does_not_strand_the_rest(
        self, scheduler, mock_repo, mock_scheduler_base
    ):
        failing = _reminder_document(status=ScheduledTaskStatus.PAUSED, repeat="0 9 * * *")
        good = _reminder_document(status=ScheduledTaskStatus.PAUSED, repeat="0 10 * * *")
        mock_repo.find_paused_for_reason.return_value = [failing, good]
        mock_repo.update_for_user.side_effect = [ConnectionError("db down"), good]

        with (
            patch("app.services.reminder_service.log") as log,
            pytest.raises(
                ExceptionGroup, match=r"^1 paused reminder\(s\) could not resume"
            ) as raised,
        ):
            await scheduler.resume_paused_for(FAKE_USER_ID, DeactivationReason.SUBSCRIPTION_LAPSED)

        log.warning.assert_called_once_with(
            "Paused reminder could not resume",
            reminder_id=failing.id,
            user_id=FAKE_USER_ID,
            error="db down",
            error_type="ConnectionError",
        )
        assert log.set.call_args_list[-1] == call(
            reminders_resumed=1, reminders_resume_reason="subscription_lapsed"
        )

        assert [call.args[0] for call in mock_repo.update_for_user.call_args_list] == [
            failing.id,
            good.id,
        ]
        assert [type(e) for e in raised.value.exceptions] == [ConnectionError]


# ---------------------------------------------------------------------------
# get_pending_task
# ---------------------------------------------------------------------------


class TestGetPendingTask:
    """The due-scan lives on reminder_repository.find_pending_before (contract-tested); here we verify delegation and the scan time."""

    async def test_returns_pending_reminders(self, scheduler, future_time, sample_payload):
        reminder = ReminderModel(
            user_id=FAKE_USER_ID,
            payload=sample_payload,
            scheduled_at=future_time,
        )
        with patch(
            "app.services.reminder_service.reminder_repository.find_pending_before",
            AsyncMock(return_value=[reminder]),
        ):
            result = await scheduler.get_pending_task(datetime.now(UTC))

        assert len(result) == 1
        assert isinstance(result[0], ReminderModel)

    async def test_returns_empty_when_no_pending(self, scheduler):
        with patch(
            "app.services.reminder_service.reminder_repository.find_pending_before",
            AsyncMock(return_value=[]),
        ):
            result = await scheduler.get_pending_task(datetime.now(UTC))

        assert result == []

    async def test_passes_scan_time_to_repository(self, scheduler):
        find_pending = AsyncMock(return_value=[])
        with patch(
            "app.services.reminder_service.reminder_repository.find_pending_before",
            find_pending,
        ):
            now = datetime.now(UTC)
            await scheduler.get_pending_task(now)

        find_pending.assert_awaited_once_with(now)


# ---------------------------------------------------------------------------
# misc
# ---------------------------------------------------------------------------


class TestJobName:
    def test_get_job_name(self, scheduler):
        assert scheduler.get_job_name() == "process_reminder"


# ---------------------------------------------------------------------------
# analytics: the scheduler is the one emitter, so the agent's reminders count too
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("mock_scheduler_base")
class TestEveryReminderChangeIsCountedOnceWhoeverMadeIt:
    @pytest.fixture
    def mock_capture(self) -> Iterator[MagicMock]:
        with patch("app.services.reminder_service.capture") as m:
            yield m

    @pytest.fixture(autouse=True)
    def creation_lease(self) -> Iterator[None]:
        lock = MagicMock(acquire=AsyncMock(return_value=True), release=AsyncMock())
        client = MagicMock()
        client.lock.return_value = lock
        with patch.object(redis_cache, "redis", client):
            yield

    @pytest.mark.parametrize(("repeat", "is_recurring"), [(None, False), ("0 9 * * *", True)])
    async def test_a_new_reminder_is_counted_with_its_recurrence(
        self, scheduler, mock_repo, mock_capture, repeat: str | None, is_recurring: bool
    ):
        mock_repo.create.return_value = _reminder_document()
        request = CreateReminderRequest(
            payload=StaticReminderPayload(title="Water", body="Drink"),
            scheduled_at=datetime.now(UTC) + timedelta(hours=1),
            repeat=repeat,
        )

        await scheduler.create_reminder(request, FAKE_USER_ID)

        mock_capture.assert_called_once_with(
            UserId(FAKE_USER_ID), ReminderCreated(is_recurring=is_recurring)
        )

    async def test_a_re_asked_reminder_is_not_counted_again(
        self, scheduler, mock_repo, mock_capture, sample_payload, future_time
    ):
        mock_repo.find_active_twin.return_value = _reminder_document()
        request = CreateReminderRequest(payload=sample_payload, scheduled_at=future_time)

        await scheduler.create_reminder(request, FAKE_USER_ID)

        mock_capture.assert_not_called()

    @pytest.mark.parametrize(("found", "expected"), [(True, [ReminderUpdated()]), (False, [])])
    async def test_an_edit_is_counted_only_when_the_reminder_existed(
        self, scheduler, mock_repo, mock_capture, found, expected
    ):
        mock_repo.get_for_user.return_value = _reminder_document()
        mock_repo.update_for_user.return_value = _reminder_document() if found else None

        await scheduler.update_reminder(
            new_object_id(), ReminderUpdate(max_occurrences=5), FAKE_USER_ID
        )

        assert [c.args[1] for c in mock_capture.call_args_list] == expected

    async def test_pausing_counts_a_pause_not_an_edit(self, scheduler, mock_repo, mock_capture):
        mock_repo.update_for_user.return_value = _reminder_document()
        reminder_id = new_object_id()

        assert await scheduler.pause(reminder_id, FAKE_USER_ID) is True

        owned_id, owner, update = mock_repo.update_for_user.call_args.args
        assert (owned_id, owner, update.status) == (
            reminder_id,
            FAKE_USER_ID,
            ReminderStatus.PAUSED,
        )
        mock_capture.assert_called_once_with(UserId(FAKE_USER_ID), ReminderPaused())

    async def test_resuming_counts_a_resume_not_an_edit(self, scheduler, mock_repo, mock_capture):
        reminder = _reminder_document(status=ScheduledTaskStatus.PAUSED)
        mock_repo.update_for_user.return_value = reminder

        await scheduler.resume(reminder)

        mock_capture.assert_called_once_with(UserId(FAKE_USER_ID), ReminderResumed())

    @pytest.mark.parametrize(("cancelled", "expected"), [(True, [ReminderDeleted()]), (False, [])])
    async def test_a_cancel_is_counted_only_when_it_cancelled_something(
        self, scheduler, mock_capture, cancelled, expected
    ):
        reminder_id = new_object_id()
        with patch.object(
            ReminderScheduler, "update_task_status", new_callable=AsyncMock, return_value=cancelled
        ) as set_status:
            assert await scheduler.cancel_task(reminder_id, FAKE_USER_ID) is cancelled

        set_status.assert_awaited_once_with(
            reminder_id, ScheduledTaskStatus.CANCELLED, user_id=FAKE_USER_ID
        )
        assert mock_capture.call_args_list == [call(UserId(FAKE_USER_ID), e) for e in expected]
