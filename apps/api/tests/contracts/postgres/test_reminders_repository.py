"""RemindersRepository on real Postgres: the scheduler's claims, scans and status writes."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from scripts.clear_default_reminder_cutoffs import clear_default_reminder_cutoffs
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation, present

from app.constants.notifications import NotificationKind
from app.db.repositories.notifications import notification_repository
from app.db.repositories.reminders import RemindersRepository
from app.models.notification.details_models import (
    MemoryReadyNotification,
    NotificationDetails,
    ReminderNotification,
)
from app.models.notification.notification_models import (
    NotificationContent,
    NotificationRecord,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
)
from app.models.reminder_models import (
    CreateReminderRequest,
    ReminderDocument,
    ReminderStatus,
    ReminderUpdate,
    StaticReminderPayload,
)
from app.models.scheduler_models import DeactivationReason, ScheduleConfig
from app.services.reminder_service import ReminderScheduler
from app.utils.errors import ReminderNotArmedError
from app.utils.occurrence import parse_occurrence_stamp
from shared.py.analytics import UserId
from shared.py.analytics.catalog.reminders import ReminderSnoozed

_MISSING_OBJECT_ID = "0" * 24
OWNER = "6812f0b3c9a14e2b7d5a9b01"
OTHER = "6812f0b3c9a14e2b7d5a9b02"
THIRD = "6812f0b3c9a14e2b7d5a9b03"

pytestmark = pytest.mark.usefixtures("pg_engine")


def _reminder(**overrides: object) -> ReminderDocument:
    data: dict[str, object] = {
        "user_id": OWNER,
        "payload": StaticReminderPayload(title="Drink water", body="stay hydrated"),
        "scheduled_at": datetime.now(UTC) + timedelta(hours=1),
        "status": ReminderStatus.SCHEDULED,
    }
    data.update(overrides)
    return ReminderDocument.model_validate(data)


@pytest.fixture
async def repo(make_user: MakeUser) -> RemindersRepository:
    for user in (OWNER, OTHER, THIRD):
        await make_user(user)
    return RemindersRepository()


async def _sql(engine: AsyncEngine, sql: str, **params: object) -> list[tuple[object, ...]]:
    async with engine.begin() as connection:
        result = await connection.execute(text(sql), params)
        return [tuple(row) for row in result.fetchall()] if result.returns_rows else []


async def _count(engine: AsyncEngine, user_id: str) -> int:
    [(count,)] = await _sql(
        engine, "SELECT count(*) FROM reminders WHERE user_id = :user_id", user_id=user_id
    )
    assert isinstance(count, int)
    return count


async def _stop_after(repo: RemindersRepository, reminder_id: str) -> datetime | None:
    reminder = await repo.get(reminder_id)
    assert reminder is not None
    return reminder.stop_after


async def _age(engine: AsyncEngine, reminder_ids: list[str], at: datetime) -> None:
    """Set updated_at behind the repository; the rollback trigger stamps now() on UPDATE, so bypass it."""
    async with engine.begin() as connection:
        await connection.execute(text("SET LOCAL session_replication_role = replica"))
        await connection.execute(
            text("UPDATE reminders SET updated_at = :at WHERE id = ANY(:ids)"),
            {"at": at, "ids": reminder_ids},
        )


class TestRemindersCore:
    async def test_a_static_reminders_text_is_columns_the_twin_lookup_reads(self, repo, pg_engine):
        created = await repo.create(_reminder())

        assert await _sql(pg_engine, "SELECT title, body FROM reminders") == [
            ("Drink water", "stay hydrated")
        ]
        twin = await repo.find_active_twin(
            OWNER,
            StaticReminderPayload(title="Drink water", body="stay hydrated"),
            None,
            created.scheduled_at,
        )
        assert twin is not None and twin.id == created.id
        assert (
            await repo.find_active_twin(
                OWNER,
                StaticReminderPayload(title="Drink water", body="another"),
                None,
                created.scheduled_at,
            )
            is None
        )

    async def test_create_stores_the_reminder_and_get_reads_back_exactly_it(self, repo, pg_engine):
        await ensure_postgres_conversation(pg_engine, "conv-1", OWNER)
        created = await repo.create(_reminder(source_conversation_id="conv-1", timezone="UTC"))

        assert len(created.id) == 24
        assert await _sql(
            pg_engine,
            "SELECT id, user_id, status, occurrence_count, payload, source_conversation_id"
            " FROM reminders",
        ) == [
            (
                created.id,
                OWNER,
                "scheduled",
                0,
                {"title": "Drink water", "body": "stay hydrated"},
                "conv-1",
            )
        ]
        fetched = await repo.get(created.id)
        assert fetched == created
        assert fetched.payload == StaticReminderPayload(title="Drink water", body="stay hydrated")

    async def test_get_missing_returns_none(self, repo):
        assert await repo.get(_MISSING_OBJECT_ID) is None

    async def test_get_for_user_isolates(self, repo):
        created = await repo.create(_reminder(user_id=OWNER))
        assert await repo.get_for_user(created.id, OWNER) == created
        assert await repo.get_for_user(created.id, "attacker") is None

    async def test_list_for_user_with_status_and_pagination_oldest_first(self, repo):
        first = await repo.create(_reminder(status=ReminderStatus.SCHEDULED))
        second = await repo.create(_reminder(status=ReminderStatus.SCHEDULED))
        done = await repo.create(_reminder(status=ReminderStatus.COMPLETED))
        await repo.create(_reminder(user_id=OTHER))

        assert [r.id for r in await repo.list_for_user(OWNER)] == [first.id, second.id, done.id]
        scheduled = await repo.list_for_user(OWNER, status=ReminderStatus.SCHEDULED)
        assert [r.id for r in scheduled] == [first.id, second.id]
        assert [r.id for r in await repo.list_for_user(OWNER, limit=1, skip=1)] == [second.id]


class TestRemindersScheduler:
    async def test_a_reminder_due_this_very_instant_is_pending(self, repo):
        instant = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)
        due = await repo.create(_reminder(scheduled_at=instant))

        assert [r.id for r in await repo.find_pending_before(instant)] == [due.id]

    async def test_the_owner_can_change_their_own_reminders_status(self, repo):
        rem = await repo.create(_reminder())

        assert await repo.set_status(rem.id, ReminderStatus.CANCELLED, user_id=OWNER) is True
        assert (await repo.get(rem.id)).status == ReminderStatus.CANCELLED

    async def test_claim_pin_window_ends_before_the_next_second(self, repo):
        armed = datetime(2026, 3, 1, 9, 0, 1, tzinfo=UTC)
        rem = await repo.create(_reminder(scheduled_at=armed))

        assert (
            await repo.claim_for_execution(
                rem.id, expected_scheduled_at=armed - timedelta(seconds=1)
            )
            is False
        )
        assert await repo.claim_for_execution(rem.id, expected_scheduled_at=armed) is True

    async def test_find_pending_before_only_due_scheduled(self, repo):
        now = datetime.now(UTC)
        due = await repo.create(
            _reminder(scheduled_at=now - timedelta(minutes=5), status=ReminderStatus.SCHEDULED)
        )
        # future — not due
        await repo.create(
            _reminder(scheduled_at=now + timedelta(hours=1), status=ReminderStatus.SCHEDULED)
        )
        # due but already completed — excluded
        await repo.create(
            _reminder(scheduled_at=now - timedelta(minutes=5), status=ReminderStatus.COMPLETED)
        )
        pending = await repo.find_pending_before(now)
        assert [r.id for r in pending] == [due.id]

    async def test_find_scheduled_between_is_the_users_armed_reminders_in_a_half_open_window(
        self, repo
    ):
        user_id = OWNER
        start = datetime(2026, 11, 10, 0, 0, tzinfo=UTC)
        end = start + timedelta(days=1)
        later = await repo.create(
            _reminder(user_id=user_id, scheduled_at=start + timedelta(hours=9))
        )
        at_start = await repo.create(_reminder(user_id=user_id, scheduled_at=start))
        await repo.create(_reminder(user_id=user_id, scheduled_at=end))
        await repo.create(_reminder(user_id=user_id, scheduled_at=start - timedelta(seconds=1)))
        await repo.create(
            _reminder(
                user_id=user_id,
                scheduled_at=start + timedelta(hours=1),
                status=ReminderStatus.COMPLETED,
            )
        )
        await repo.create(_reminder(user_id=OTHER, scheduled_at=start + timedelta(hours=1)))

        found = await repo.find_scheduled_between(user_id, start, end)

        assert [r.id for r in found] == [at_start.id, later.id]

    async def test_set_status_reschedule_fields_and_user_guard(self, repo):
        rem = await repo.create(_reminder())
        run_at = datetime.now(UTC) + timedelta(days=1)
        ok = await repo.set_status(
            rem.id, ReminderStatus.SCHEDULED, occurrence_count=4, scheduled_at=run_at
        )
        assert ok is True
        fetched = await repo.get(rem.id)
        assert fetched is not None
        assert (fetched.status, fetched.occurrence_count, fetched.scheduled_at) == (
            ReminderStatus.SCHEDULED,
            4,
            run_at,
        )
        # wrong user does not match; worker path (no user) does
        assert await repo.set_status(rem.id, ReminderStatus.COMPLETED, user_id="x") is False
        assert await repo.set_status(rem.id, ReminderStatus.COMPLETED) is True
        assert (await repo.get(rem.id)).status == ReminderStatus.COMPLETED

    async def test_a_system_pause_is_found_by_its_reason_and_a_resume_clears_it(self, repo):
        owner = OWNER
        lapsed = await repo.create(_reminder(user_id=owner, repeat="0 9 * * *"))
        by_user = await repo.create(_reminder(user_id=owner, repeat="0 9 * * *"))
        await repo.set_status(
            lapsed.id, ReminderStatus.PAUSED, pause_reason=DeactivationReason.SUBSCRIPTION_LAPSED
        )
        await repo.set_status(by_user.id, ReminderStatus.PAUSED)

        found = await repo.find_paused_for_reason(owner, DeactivationReason.SUBSCRIPTION_LAPSED)
        assert [r.id for r in found] == [lapsed.id]
        assert found[0].pause_reason is DeactivationReason.SUBSCRIPTION_LAPSED

        await repo.update_for_user(
            lapsed.id, owner, ReminderUpdate(status=ReminderStatus.SCHEDULED, pause_reason=None)
        )
        assert (await repo.get(lapsed.id)).pause_reason is None
        assert (
            await repo.find_paused_for_reason(owner, DeactivationReason.SUBSCRIPTION_LAPSED) == []
        )

    async def test_a_stored_row_that_breaks_the_schedule_rule_still_loads(self, repo, pg_engine):
        rem = await repo.create(_reminder(repeat="0 9 * * *"))
        await _sql(pg_engine, "UPDATE reminders SET repeat = '* * * * *' WHERE id = :id", id=rem.id)

        assert (await repo.get(rem.id)).repeat == "* * * * *"

    async def test_set_status_missing_returns_false(self, repo):
        assert await repo.set_status(_MISSING_OBJECT_ID, ReminderStatus.COMPLETED) is False

    async def test_claim_for_execution_is_atomic(self, repo):
        rem = await repo.create(_reminder(status=ReminderStatus.SCHEDULED))
        assert await repo.claim_for_execution(rem.id) is True
        # second claim fails — already EXECUTING
        assert await repo.claim_for_execution(rem.id) is False
        assert (await repo.get(rem.id)).status == ReminderStatus.EXECUTING

    async def test_of_racing_duplicate_jobs_exactly_one_claims_the_fire(self, repo):
        armed = (datetime.now(UTC) - timedelta(minutes=1)).replace(microsecond=0)
        rem = await repo.create(_reminder(scheduled_at=armed, status=ReminderStatus.SCHEDULED))

        claims = await asyncio.gather(
            *(repo.claim_for_execution(rem.id, expected_scheduled_at=armed) for _ in range(12))
        )

        assert claims.count(True) == 1
        assert (await repo.get(rem.id)).status == ReminderStatus.EXECUTING

    async def test_claim_pin_rejects_a_stale_occurrence(self, repo):
        """Status alone is not enough for RECURRING: two pods' jobs for the same overdue reminder must not both claim it once one has re-armed the row for the next occurrence."""
        first_run = (datetime.now(UTC) - timedelta(minutes=5)).replace(microsecond=0)
        next_run = first_run + timedelta(days=1)
        rem = await repo.create(_reminder(scheduled_at=first_run, status=ReminderStatus.SCHEDULED))

        assert await repo.claim_for_execution(rem.id, expected_scheduled_at=first_run) is True
        # The run finishes and re-arms the series for tomorrow.
        assert (
            await repo.set_status(
                rem.id, ReminderStatus.SCHEDULED, occurrence_count=1, scheduled_at=next_run
            )
            is True
        )

        # The sibling pod's job, still armed for the occurrence that already ran.
        assert await repo.claim_for_execution(rem.id, expected_scheduled_at=first_run) is False
        # ...and the rejection leaves tomorrow's occurrence claimable.
        assert await repo.claim_for_execution(rem.id, expected_scheduled_at=next_run) is True

    async def test_find_stale_executing_returns_only_wedged_rows(self, repo, pg_engine):
        """A row stuck EXECUTING since before the cutoff (a worker died without re-arming) never fires again unless the recovery sweep finds it."""
        now = datetime.now(UTC)
        wedged = await repo.create(_reminder(status=ReminderStatus.EXECUTING))
        await _age(pg_engine, [wedged.id], now - timedelta(hours=2))
        # Executing but only just claimed — a live run, must not be reaped.
        await repo.create(_reminder(status=ReminderStatus.EXECUTING))
        # Old but not executing — not a candidate.
        aged_scheduled = await repo.create(_reminder(status=ReminderStatus.SCHEDULED))
        await _age(pg_engine, [aged_scheduled.id], now - timedelta(hours=2))

        stale = await repo.find_stale_executing(now - timedelta(hours=1))

        assert [r.id for r in stale] == [wedged.id]

    async def test_a_claim_started_exactly_at_the_cutoff_is_not_yet_stale(self, repo, pg_engine):
        cutoff = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)
        rem = await repo.create(_reminder(status=ReminderStatus.EXECUTING))
        await _age(pg_engine, [rem.id], cutoff)

        assert await repo.find_stale_executing(cutoff) == []

    async def test_claim_without_a_pin_still_claims(self, repo):
        """Jobs enqueued before the stamp existed carry none — a deploy must not strand them."""
        rem = await repo.create(_reminder(status=ReminderStatus.SCHEDULED))
        assert await repo.claim_for_execution(rem.id) is True

    async def test_claim_pin_survives_the_real_stamp_round_trip(self, repo):
        """The pin must match the armed occurrence through ARQ's real int-seconds stamp, not the sub-second instant the row holds."""
        armed = datetime.now(UTC) + timedelta(minutes=10)
        assert armed.microsecond, "fixture must carry a sub-second component"
        rem = await repo.create(_reminder(scheduled_at=armed, status=ReminderStatus.SCHEDULED))

        _, stamp = ReminderScheduler()._build_job_args(rem.id, armed)
        expected = parse_occurrence_stamp(stamp, rem.id)

        # The neighbouring seconds stay rejected — matching the armed second must
        # not degrade into matching anything.
        for skew in (-1, 1):
            assert (
                await repo.claim_for_execution(
                    rem.id, expected_scheduled_at=present(expected) + timedelta(seconds=skew)
                )
                is False
            )
        assert await repo.claim_for_execution(rem.id, expected_scheduled_at=expected) is True


class TestReminderPauseTime:
    async def test_a_pause_stamps_when_and_any_other_status_clears_it(self, repo):
        reminder = await repo.create(_reminder(user_id=OWNER, repeat="0 9 * * *"))
        assert reminder.paused_at is None

        await repo.set_status(
            reminder.id, ReminderStatus.PAUSED, pause_reason=DeactivationReason.USER_DORMANT
        )
        paused = await repo.get(reminder.id)
        await repo.set_status(reminder.id, ReminderStatus.PAUSED)
        still = await repo.get(reminder.id)
        await repo.update_for_user(
            reminder.id, OWNER, ReminderUpdate(status=ReminderStatus.SCHEDULED, pause_reason=None)
        )
        resumed = await repo.get(reminder.id)

        assert paused.paused_at is not None
        # Pausing a paused reminder keeps when the pause began.
        assert still.paused_at == paused.paused_at
        assert (resumed.status, resumed.paused_at) == (ReminderStatus.SCHEDULED, None)

    async def test_a_reminder_that_is_not_paused_cannot_carry_a_pause_time(self, repo, pg_engine):
        reminder = await repo.create(_reminder(user_id=OWNER))

        with pytest.raises(IntegrityError, match="paused_at_only_while_paused"):
            await _sql(
                pg_engine, "UPDATE reminders SET paused_at = now() WHERE id = :id", id=reminder.id
            )


class TestRemindersUpdate:
    async def test_update_for_user_partial_and_scoped(self, repo):
        owner = OWNER
        rem = await repo.create(_reminder(user_id=owner, repeat=None))
        before = rem.updated_at
        updated = await repo.update_for_user(
            rem.id, owner, ReminderUpdate(repeat="0 9 * * *", max_occurrences=5)
        )
        assert updated is not None
        assert updated.repeat == "0 9 * * *"
        assert updated.max_occurrences == 5
        assert updated.payload.title == "Drink water"  # untouched
        assert updated.updated_at >= before
        # cross-user is a no-op
        assert (
            await repo.update_for_user(rem.id, "attacker", ReminderUpdate(repeat="0 8 * * *"))
            is None
        )

    async def test_delete_finished_before(self, repo, pg_engine):
        now = datetime.now(UTC)
        old_done = await repo.create(_reminder(status=ReminderStatus.COMPLETED))
        old_cancelled = await repo.create(_reminder(status=ReminderStatus.CANCELLED))
        active = await repo.create(_reminder(status=ReminderStatus.SCHEDULED))
        # The active one is old too, proving the status filter, not just the date, gates it.
        await _age(pg_engine, [old_done.id, old_cancelled.id, active.id], now - timedelta(days=40))
        # A recently-finished reminder (updated_at=now) must survive the cutoff.
        recent_done = await repo.create(_reminder(status=ReminderStatus.COMPLETED))

        deleted = await repo.delete_finished_before(now - timedelta(days=30))
        assert deleted == 2
        assert await repo.get(active.id) is not None
        assert await repo.get(recent_done.id) is not None
        assert await repo.get(old_done.id) is None
        assert await repo.get(old_cancelled.id) is None

    async def test_a_reminder_finished_exactly_at_the_cutoff_is_kept(self, repo, pg_engine):
        cutoff = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)
        done = await repo.create(_reminder(status=ReminderStatus.COMPLETED))
        await _age(pg_engine, [done.id], cutoff)

        assert await repo.delete_finished_before(cutoff) == 0
        assert await repo.get(done.id) is not None

    async def test_update_replaces_payload(self, repo):
        owner = OWNER
        rem = await repo.create(_reminder(user_id=owner))
        updated = await repo.update_for_user(
            rem.id,
            owner,
            ReminderUpdate(payload=StaticReminderPayload(title="New", body="body")),
        )
        assert updated is not None
        assert updated.payload == StaticReminderPayload(title="New", body="body")


def _create_request(title: str = "Drink water", **overrides: object) -> CreateReminderRequest:
    data: dict[str, object] = {
        "payload": StaticReminderPayload(title=title, body="stay hydrated"),
        "scheduled_at": datetime(2099, 1, 1, 9, 0, tzinfo=UTC),
    }
    data.update(overrides)
    return CreateReminderRequest.model_validate(data)


@pytest.fixture
def scheduler() -> Iterator[ReminderScheduler]:
    """Yield the real scheduler with only the ARQ enqueue stubbed, so the dedupe runs on real Postgres + Redis."""
    service = ReminderScheduler()
    with patch.object(service, "schedule_task", new=AsyncMock()):
        yield service


class TestReminderCreationIsIdempotent:
    @pytest.mark.regression
    async def test_the_same_reminder_asked_for_twice_is_created_once(
        self, scheduler, repo, pg_engine
    ):
        owner = OWNER
        first = await scheduler.create_reminder(_create_request(), user_id=owner)
        second = await scheduler.create_reminder(_create_request(), user_id=owner)

        assert await _count(pg_engine, owner) == 1
        assert second.reminder_id == first.reminder_id
        assert (first.created, second.created) == (True, False)
        # The twin is armed again under the same reminder id; its job id dedupes the second arm.
        armed = [call.args[0] for call in scheduler.schedule_task.await_args_list]
        assert armed == [first.reminder_id, first.reminder_id]

    @pytest.mark.regression
    async def test_two_identical_creates_at_once_still_make_one_reminder(
        self, scheduler, repo, pg_engine
    ):
        owner = OWNER
        results = await asyncio.gather(
            scheduler.create_reminder(_create_request(), user_id=owner),
            scheduler.create_reminder(_create_request(), user_id=owner),
        )

        assert await _count(pg_engine, owner) == 1
        assert sorted(r.created for r in results) == [False, True]

    async def test_a_finished_reminder_does_not_block_asking_again(
        self, scheduler, repo, pg_engine
    ):
        owner = OWNER
        first = await scheduler.create_reminder(_create_request(), user_id=owner)
        await repo.set_status(first.reminder_id, ReminderStatus.CANCELLED)

        again = await scheduler.create_reminder(_create_request(), user_id=owner)

        assert again.created
        assert await _count(pg_engine, owner) == 2

    @pytest.mark.parametrize(
        "other",
        [
            {"title": "Stretch"},
            {"scheduled_at": datetime(2099, 1, 1, 10, 0, tzinfo=UTC)},
            {"repeat": "0 9 * * *"},
        ],
    )
    async def test_a_different_text_or_schedule_is_a_different_reminder(
        self, scheduler, repo, pg_engine, other
    ):
        owner = OWNER
        await scheduler.create_reminder(_create_request(), user_id=owner)
        result = await scheduler.create_reminder(_create_request(**other), user_id=owner)

        assert result.created
        assert await _count(pg_engine, owner) == 2

    async def test_a_one_time_reminder_is_not_the_twin_of_a_recurring_one(
        self, scheduler, repo, pg_engine
    ):
        owner = OWNER
        await scheduler.create_reminder(_create_request(repeat="0 9 * * *"), user_id=owner)
        result = await scheduler.create_reminder(_create_request(), user_id=owner)

        assert result.created
        assert await _count(pg_engine, owner) == 2

    async def test_another_users_identical_reminder_is_not_theirs(self, scheduler, repo):
        await scheduler.create_reminder(_create_request(), user_id=OWNER)
        result = await scheduler.create_reminder(_create_request(), user_id=OTHER)

        assert result.created


async def test_scheduled_for_user_is_every_armed_reminder_of_that_user(repo):
    owner = OWNER
    soon = await repo.create(_reminder(user_id=owner))
    overdue = await repo.create(
        _reminder(user_id=owner, scheduled_at=datetime.now(UTC) - timedelta(days=1))
    )
    await repo.create(_reminder(user_id=owner, status=ReminderStatus.COMPLETED))
    await repo.create(_reminder(user_id=OTHER))

    found = await repo.find_scheduled_for_user(owner)

    assert sorted(r.id for r in found) == sorted([soon.id, overdue.id])


async def test_only_cutoffs_the_retired_default_set_are_cleared(
    repo: RemindersRepository, pg_engine: AsyncEngine
) -> None:
    created = datetime(2026, 11, 22, 9, 30, 15, 250_000, tzinfo=UTC)
    cutoffs = {
        "default": created + timedelta(days=180) - timedelta(seconds=8),
        "chosen that very day": (created + timedelta(days=180)).replace(microsecond=0),
        "chosen": created + timedelta(days=179),
        "chosen later": created + timedelta(days=181),
        "none": None,
    }
    ids = {
        name: (await repo.create(_reminder(repeat="0 9 1 8 *", stop_after=cutoff))).id
        for name, cutoff in cutoffs.items()
    }
    finished = await repo.create(
        _reminder(status=ReminderStatus.COMPLETED, stop_after=cutoffs["default"])
    )
    paused = await repo.create(
        _reminder(status=ReminderStatus.PAUSED, stop_after=cutoffs["default"])
    )
    await _sql(pg_engine, "UPDATE reminders SET created_at = :at", at=created)

    assert await clear_default_reminder_cutoffs(apply=False) == 2
    assert await _stop_after(repo, ids["default"]) == cutoffs["default"]
    assert await clear_default_reminder_cutoffs(apply=True) == 2

    left = {name: await _stop_after(repo, reminder_id) for name, reminder_id in ids.items()}
    assert left == {**cutoffs, "default": None}
    assert await _stop_after(repo, paused.id) is None
    assert await _stop_after(repo, finished.id) == cutoffs["default"]


FIRED = "6f1f6f0e-0b0d-4c59-9d52-4a3f1f7f0a11"


async def _fired(
    reminder: ReminderDocument,
    notification: str = FIRED,
    *,
    to: str = OWNER,
    details: NotificationDetails | None = None,
) -> None:
    """Store the notification the reminder arrived as, or one of another kind."""
    now = datetime.now(UTC)
    await notification_repository.insert_if_absent(
        NotificationRecord(
            id=notification,
            user_id=to,
            status=NotificationStatus.DELIVERED,
            created_at=now,
            original_request=NotificationRequest(
                id=notification,
                user_id=to,
                created_at=now,
                source=NotificationSourceEnum.AI_REMINDER,
                content=NotificationContent(title="Drink water", body="stay hydrated"),
                details=details
                or ReminderNotification(kind=NotificationKind.REMINDER, reminder_id=reminder.id),
            ),
        )
    )


@pytest.fixture
def captured() -> Iterator[MagicMock]:
    with patch("app.services.reminder_service.capture") as capture:
        yield capture


class TestSnooze:
    async def test_it_comes_again_in_an_hour_and_the_series_keeps_its_schedule(
        self, scheduler, repo, pg_engine, captured
    ):
        await ensure_postgres_conversation(pg_engine, "asked-in", OWNER)
        series = await repo.create(
            _reminder(
                repeat="0 9 * * *",
                timezone="Asia/Kolkata",
                occurrence_count=3,
                source_conversation_id="asked-in",
            )
        )
        await _fired(series)
        before = datetime.now(UTC)

        again = present(await scheduler.snooze(series.id, FIRED, OWNER))

        stored = present(await repo.get_for_user(again.id, OWNER))
        assert (stored.payload, stored.repeat, stored.timezone, stored.status) == (
            series.payload,
            None,
            "Asia/Kolkata",
            ReminderStatus.SCHEDULED,
        )
        assert stored.source_conversation_id == "asked-in"
        hour = timedelta(hours=1)
        assert before + hour <= present(stored.scheduled_at) <= datetime.now(UTC) + hour
        assert await repo.get_for_user(series.id, OWNER) == series
        scheduler.schedule_task.assert_awaited_once_with(
            again.id, ScheduleConfig(scheduled_at=stored.scheduled_at)
        )
        captured.assert_called_once_with(UserId(OWNER), ReminderSnoozed())

    async def test_one_firing_is_snoozed_once_however_often_it_is_tapped(
        self, scheduler, repo, pg_engine, captured
    ):
        reminder = await repo.create(_reminder())
        await _fired(reminder)

        first, second = await asyncio.gather(
            *(scheduler.snooze(reminder.id, FIRED, OWNER) for _ in range(2))
        )

        assert present(first).id == present(second).id
        assert present(first).scheduled_at == present(second).scheduled_at
        assert await _count(pg_engine, OWNER) == 2
        captured.assert_called_once()
        # Both arm it, in case the tap that stored it died there.
        assert [c.args[0] for c in scheduler.schedule_task.await_args_list] == [
            present(first).id
        ] * 2

    async def test_a_late_retry_does_not_send_what_was_sent_already(
        self, scheduler, repo, captured
    ):
        reminder = await repo.create(_reminder())
        await _fired(reminder)
        again = present(await scheduler.snooze(reminder.id, FIRED, OWNER))
        await repo.update_for_user(again.id, OWNER, ReminderUpdate(status=ReminderStatus.COMPLETED))
        scheduler.schedule_task.reset_mock()

        late = present(await scheduler.snooze(reminder.id, FIRED, OWNER))

        assert (late.id, late.status) == (again.id, ReminderStatus.COMPLETED)
        scheduler.schedule_task.assert_not_awaited()

    async def test_the_snoozed_reminder_can_be_snoozed_again(self, scheduler, repo, captured):
        reminder = await repo.create(_reminder())
        await _fired(reminder)
        again = present(await scheduler.snooze(reminder.id, FIRED, OWNER))
        later = "0c9d4a4c-4c54-4a0c-8a53-1f6f35f3a2b7"
        await _fired(again, later)

        third = present(await scheduler.snooze(again.id, later, OWNER))

        assert third.id not in {reminder.id, again.id}

    async def test_only_the_owner_snoozes_a_reminder_that_fired(
        self, scheduler, repo, pg_engine, captured
    ):
        reminder, unfired = await repo.create(_reminder()), await repo.create(_reminder())
        await _fired(reminder)

        assert await scheduler.snooze(reminder.id, FIRED, OTHER) is None
        assert await scheduler.snooze(unfired.id, FIRED, OWNER) is None
        assert await scheduler.snooze(reminder.id, "no-such-notification", OWNER) is None
        assert await scheduler.snooze(_MISSING_OBJECT_ID, FIRED, OWNER) is None
        assert await _count(pg_engine, OWNER) == 2
        captured.assert_not_called()

    @pytest.mark.parametrize(
        "arrived",
        [
            pytest.param({"to": OTHER}, id="to-someone-else"),
            pytest.param(
                {"details": MemoryReadyNotification(kind=NotificationKind.MEMORY_READY)},
                id="not-as-a-reminder",
            ),
        ],
    )
    async def test_another_notification_is_not_the_reminders_firing(
        self, scheduler, repo, captured, arrived
    ):
        reminder = await repo.create(_reminder())
        await _fired(reminder, **arrived)

        assert await scheduler.snooze(reminder.id, FIRED, OWNER) is None

    async def test_a_snooze_the_queue_did_not_take_says_so(self, scheduler, repo, captured):
        reminder = await repo.create(_reminder())
        await _fired(reminder)
        scheduler.schedule_task.return_value = False

        with pytest.raises(ReminderNotArmedError):
            await scheduler.snooze(reminder.id, FIRED, OWNER)
