"""When the briefs run: the user's per-kind schedule and hour, pushed past quiet hours."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from tests.brief_schedule_helpers import NO_BRIEFS, WEEKLY_ONLY, daily_brief, weekly_brief
from tests.factories import make_user_id
from tests.helpers import captured_wide_event, last_await
import time_machine

from app.constants.briefing import (
    DAILY_BRIEFING_WORKFLOW_KEY,
    WEEKLY_DIGEST_WORKFLOW_KEY,
    BriefChannel,
    DailyBriefDays,
)
from app.constants.error_codes import BRIEF_DELIVERY_WORKFLOWS_EXIST
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.briefings import briefing_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.users import user_repository
from app.db.repositories.workflows import workflow_repository
from app.models.brief_settings_models import (
    BriefingSchedule,
)
from app.models.briefing_state_models import BriefingStateDocument, BriefingStateUpdate
from app.models.quiet_hours_models import DEFAULT_QUIET_HOURS, QuietHours
from app.models.scheduler_models import DeactivationReason
from app.models.user_models import UserDocument
from app.models.workflow_models import TriggerConfig, TriggerType
from app.services.briefing import run_times, schedule
from app.services.workflow.service import WorkflowService
from app.utils.errors import AppError
from app.workers.brief_slots import slot_minute
from shared.py.analytics import UserId
from shared.py.analytics.catalog.settings import (
    SettingsBriefingScheduleUpdated,
    SettingsBriefsOffBlocked,
    SettingsBriefsOffResolved,
)

USER_ID = make_user_id()
_TZ = "Asia/Kolkata"
# 07:05 on 14 Oct in Kolkata.
_NOW = datetime(2026, 10, 14, 1, 35, tzinfo=UTC)
_TODAY_START = datetime(2026, 10, 13, 18, 30, tzinfo=UTC)
_TOMORROW_START = datetime(2026, 10, 14, 18, 30, tzinfo=UTC)
_WEEKLY_CRON = "0 17 * * 0"
_WEEKDAYS = BriefingSchedule(daily=daily_brief(days=DailyBriefDays.WEEKDAYS))


def _slot(hour_and_days: str) -> str:
    """Return the cron at the user's slot minute, as every stored brief cron is."""
    return f"{slot_minute(USER_ID)} {hour_and_days}"


def _workflow(
    key: str,
    cron: str,
    timezone: str = _TZ,
    *,
    activated: bool = True,
    reason: DeactivationReason | None = None,
) -> MagicMock:
    workflow = MagicMock(
        id=f"wf-{key}", system_workflow_key=key, activated=activated, deactivated_reason=reason
    )
    workflow.trigger_config = TriggerConfig(
        type=TriggerType.SCHEDULE, cron_expression=cron, timezone=timezone
    )
    return workflow


def _user(
    seams: "Seams",
    quiet_hours: QuietHours,
    timezone: str = _TZ,
    briefs: BriefingSchedule | None = None,
) -> UserDocument:
    """Store a user and their briefing schedule, as the repositories hold them; return the user."""
    seams.user = UserDocument(
        email="user@example.com", id=USER_ID, timezone=timezone, quiet_hours=quiet_hours
    )
    seams.store.schedule = briefs or BriefingSchedule()
    return seams.user


@dataclass
class Seams:
    find: AsyncMock
    update: AsyncMock
    was_delivered: AsyncMock
    activate: AsyncMock
    deactivate: AsyncMock
    is_paid: AsyncMock
    capture: MagicMock
    #: The user's briefing_state row, as state_for reads it and upsert writes it.
    store: BriefingStateDocument
    user: UserDocument | None


@pytest.fixture
def seams(monkeypatch: pytest.MonkeyPatch) -> Iterator[Seams]:
    s = Seams(
        find=AsyncMock(
            return_value=[
                _workflow(DAILY_BRIEFING_WORKFLOW_KEY, _slot("8 * * *")),
                _workflow(WEEKLY_DIGEST_WORKFLOW_KEY, _slot("17 * * 0")),
            ]
        ),
        update=AsyncMock(return_value=MagicMock()),
        was_delivered=AsyncMock(return_value=False),
        activate=AsyncMock(return_value=MagicMock()),
        deactivate=AsyncMock(return_value=MagicMock()),
        is_paid=AsyncMock(return_value=True),
        capture=MagicMock(),
        store=BriefingStateDocument(user_id=USER_ID),
        user=UserDocument(
            email="user@example.com", id=USER_ID, timezone=_TZ, quiet_hours=DEFAULT_QUIET_HOURS
        ),
    )

    async def state_for(user_id: str) -> BriefingStateDocument:
        assert user_id == USER_ID
        return s.store

    async def upsert(user_id: str, update: BriefingStateUpdate) -> None:
        assert user_id == USER_ID
        s.store = s.store.model_copy(
            update={field: getattr(update, field) for field in update.model_fields_set}
        )

    async def get_user(user_id: str) -> UserDocument | None:
        assert user_id == USER_ID
        return s.user

    monkeypatch.setattr(briefing_state_repository, "state_for", state_for)
    monkeypatch.setattr(briefing_state_repository, "upsert", upsert)
    monkeypatch.setattr(user_repository, "get", get_user)
    monkeypatch.setattr(WorkflowService, "activate_workflow", s.activate)
    monkeypatch.setattr(WorkflowService, "deactivate_workflow", s.deactivate)
    monkeypatch.setattr(schedule, "is_paid", s.is_paid)
    monkeypatch.setattr(schedule, "capture", s.capture)
    monkeypatch.setattr(workflow_repository, "find_system_workflows", s.find)
    monkeypatch.setattr(
        workflow_repository, "find_brief_delivery_for_user", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(WorkflowService, "update_workflow", s.update)
    monkeypatch.setattr(briefing_repository, "was_delivered", s.was_delivered)
    monkeypatch.setattr(briefing_repository, "list_recent", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        todo_repository, "find_latest_by_external_ref", AsyncMock(return_value=None)
    )
    with time_machine.travel(_NOW, tick=False):
        yield s


def _moves(update: AsyncMock) -> dict[str, tuple[str | None, str | None, object]]:
    """Map each moved workflow to its new cron, timezone and next-run base."""
    return {
        call.args[0]: (
            call.args[1].trigger_config.cron_expression,
            call.args[1].trigger_config.timezone,
            call.kwargs["next_run_base"],
        )
        for call in update.await_args_list
    }


class TestBriefsAreSpreadAcrossTheirHour:
    def test_two_users_with_one_hour_fire_at_their_own_minutes(self) -> None:
        """Every brief fired at minute 0 of its hour, the whole hour's users in one second."""
        crons = {
            run_times.briefing_cron(
                DAILY_BRIEFING_WORKFLOW_KEY,
                UserDocument(email="user@example.com", id=u),
                BriefingSchedule(),
            )
            for u in (
                "fc95297aa4f56781f0decb7d",
                "eb1c58aa404f0ada5e83d6c2",
                "737504aa40700b13a13fb064",
                "7544d32245b8a800eaefb7aa",
            )
        }

        assert len(crons) > 1
        assert all(cron.endswith(" 8 * * *") for cron in crons)


class TestResyncBriefingSchedules:
    async def test_new_quiet_hours_move_only_the_daily_brief(self, seams: Seams) -> None:
        await schedule.resync_briefing_schedules(
            _user(seams, QuietHours(enabled=True, start_hour=0, end_hour=10))
        )

        seams.find.assert_awaited_once_with(
            USER_ID, (DAILY_BRIEFING_WORKFLOW_KEY, WEEKLY_DIGEST_WORKFLOW_KEY)
        )
        assert _moves(seams.update) == {"wf-daily_briefing": (_slot("10 * * *"), _TZ, _TODAY_START)}
        assert last_await(seams.update).args[2] == USER_ID

    async def test_a_new_timezone_moves_both_briefs_onto_it(self, seams: Seams) -> None:
        await schedule.resync_briefing_schedules(
            _user(seams, DEFAULT_QUIET_HOURS, timezone="America/New_York")
        )

        # 21:35 on the 13th in New York: that day, on that clock, is "today".
        new_york_today = datetime(2026, 10, 13, 4, 0, tzinfo=UTC)
        assert _moves(seams.update) == {
            "wf-daily_briefing": (_slot("8 * * *"), "America/New_York", new_york_today),
            "wf-weekly_digest": (_slot("17 * * 0"), "America/New_York", new_york_today),
        }

    async def test_a_brief_already_delivered_today_is_counted_from_tomorrow(
        self, seams: Seams
    ) -> None:
        """A same-day move after today's brief went out never fires a second one."""
        seams.was_delivered.return_value = True

        await schedule.resync_briefing_schedules(
            _user(seams, QuietHours(enabled=True, start_hour=0, end_hour=10))
        )

        seams.was_delivered.assert_awaited_once_with(USER_ID, date(2026, 10, 14), "daily")
        assert _moves(seams.update)["wf-daily_briefing"][2] == _TOMORROW_START

    async def test_a_brief_already_in_place_does_not_stop_the_other_moving(
        self, seams: Seams
    ) -> None:
        seams.find.return_value = [
            _workflow(DAILY_BRIEFING_WORKFLOW_KEY, _slot("8 * * *"), timezone="America/New_York"),
            _workflow(WEEKLY_DIGEST_WORKFLOW_KEY, _slot("17 * * 0")),
        ]

        await schedule.resync_briefing_schedules(
            _user(seams, DEFAULT_QUIET_HOURS, timezone="America/New_York")
        )

        assert list(_moves(seams.update)) == ["wf-weekly_digest"]

    async def test_a_user_with_only_the_weekly_recap_has_it_moved(self, seams: Seams) -> None:
        seams.find.return_value = [_workflow(WEEKLY_DIGEST_WORKFLOW_KEY, _WEEKLY_CRON)]

        await schedule.resync_briefing_schedules(
            _user(seams, DEFAULT_QUIET_HOURS, timezone="America/New_York")
        )

        assert list(_moves(seams.update)) == ["wf-weekly_digest"]

    async def test_quiet_hours_that_leave_8_free_change_nothing(self, seams: Seams) -> None:
        await schedule.resync_briefing_schedules(
            _user(seams, QuietHours(enabled=True, start_hour=23, end_hour=7))
        )

        seams.update.assert_not_awaited()

    async def test_a_user_without_the_briefs_has_nothing_to_move(self, seams: Seams) -> None:
        seams.find.return_value = []

        await schedule.resync_briefing_schedules(
            _user(seams, QuietHours(enabled=True, start_hour=0, end_hour=10))
        )

        seams.update.assert_not_awaited()

    async def test_a_brief_that_vanished_mid_update_fails_loud(self, seams: Seams) -> None:
        seams.update.return_value = None

        with pytest.raises(LookupError, match="wf-daily_briefing vanished while it was moved"):
            await schedule.resync_briefing_schedules(
                _user(seams, QuietHours(enabled=True, start_hour=0, end_hour=10))
            )


def _switched(mock: AsyncMock) -> list[str]:
    return [made.args[0] for made in mock.await_args_list]


class TestTheScheduleSwitchesTheBriefs:
    async def test_weekdays_keeps_both_briefs_and_moves_the_daily_to_monday_to_friday(
        self, seams: Seams
    ) -> None:
        await schedule.resync_briefing_schedules(
            _user(seams, DEFAULT_QUIET_HOURS, briefs=_WEEKDAYS)
        )

        assert _moves(seams.update) == {
            "wf-daily_briefing": (_slot("8 * * 1-5"), _TZ, _TODAY_START)
        }
        seams.activate.assert_not_awaited()
        seams.deactivate.assert_not_awaited()

    async def test_weekly_only_switches_off_the_daily_brief_alone(self, seams: Seams) -> None:
        await schedule.resync_briefing_schedules(
            _user(seams, DEFAULT_QUIET_HOURS, briefs=WEEKLY_ONLY)
        )

        assert _switched(seams.deactivate) == ["wf-daily_briefing"]
        assert last_await(seams.deactivate).args[1] == USER_ID
        seams.activate.assert_not_awaited()

    async def test_off_switches_off_both_briefs(self, seams: Seams) -> None:
        await schedule.resync_briefing_schedules(
            _user(seams, DEFAULT_QUIET_HOURS, briefs=NO_BRIEFS)
        )

        assert _switched(seams.deactivate) == ["wf-daily_briefing", "wf-weekly_digest"]

    async def test_daily_switches_the_briefs_back_on_for_a_paying_user(self, seams: Seams) -> None:
        seams.find.return_value = [
            _workflow(DAILY_BRIEFING_WORKFLOW_KEY, "0 8 * * *", activated=False),
            _workflow(WEEKLY_DIGEST_WORKFLOW_KEY, _WEEKLY_CRON, activated=False),
        ]

        await schedule.resync_briefing_schedules(_user(seams, DEFAULT_QUIET_HOURS))

        assert seams.activate.await_args_list == [
            call("wf-daily_briefing", USER_ID),
            call("wf-weekly_digest", USER_ID),
        ]
        seams.is_paid.assert_awaited_with(USER_ID)

    async def test_a_free_users_briefs_stay_off(self, seams: Seams) -> None:
        seams.is_paid.return_value = False
        seams.find.return_value = [
            _workflow(DAILY_BRIEFING_WORKFLOW_KEY, "0 8 * * *", activated=False),
        ]

        await schedule.resync_briefing_schedules(_user(seams, DEFAULT_QUIET_HOURS))

        seams.activate.assert_not_awaited()

    async def test_a_free_users_briefs_wait_for_pro_as_a_lapsed_subscription(
        self, seams: Seams
    ) -> None:
        """Left off with no reason, the restore on upgrade never switched them on."""
        seams.is_paid.return_value = False
        seams.find.return_value = [
            _workflow(DAILY_BRIEFING_WORKFLOW_KEY, "0 8 * * *", activated=False),
            _workflow(
                WEEKLY_DIGEST_WORKFLOW_KEY,
                _WEEKLY_CRON,
                activated=False,
                reason=DeactivationReason.SUBSCRIPTION_LAPSED,
            ),
        ]

        await schedule.resync_briefing_schedules(_user(seams, DEFAULT_QUIET_HOURS))

        seams.activate.assert_not_awaited()
        assert [
            (call.args[0], call.kwargs["reason"]) for call in seams.deactivate.await_args_list
        ] == [("wf-daily_briefing", DeactivationReason.SUBSCRIPTION_LAPSED)]

    async def test_a_brief_the_schedule_drops_no_longer_waits_for_pro(self, seams: Seams) -> None:
        seams.is_paid.return_value = False
        seams.find.return_value = [
            _workflow(
                DAILY_BRIEFING_WORKFLOW_KEY,
                "0 8 * * *",
                activated=False,
                reason=DeactivationReason.SUBSCRIPTION_LAPSED,
            ),
        ]

        await schedule.resync_briefing_schedules(
            _user(seams, DEFAULT_QUIET_HOURS, briefs=WEEKLY_ONLY)
        )

        [call] = seams.deactivate.await_args_list
        assert (call.args[0], call.kwargs["reason"]) == ("wf-daily_briefing", None)

    async def test_a_brief_that_vanished_mid_switch_fails_loud(self, seams: Seams) -> None:
        seams.deactivate.return_value = None

        with pytest.raises(LookupError, match="wf-daily_briefing vanished while it was switched"):
            await schedule.resync_briefing_schedules(
                _user(seams, DEFAULT_QUIET_HOURS, briefs=NO_BRIEFS)
            )


class TestSetBriefingSchedule:
    async def test_the_schedule_is_stored_the_briefs_moved_and_the_change_reported(
        self, seams: Seams, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        capture = MagicMock()
        monkeypatch.setattr(schedule, "capture", capture)
        wanted = BriefingSchedule(
            daily=daily_brief(enabled=False, hour=9, channels=[BriefChannel.CHAT]),
            weekly=weekly_brief(channels=[BriefChannel.EMAIL, BriefChannel.CHAT]),
        )

        async with captured_wide_event() as event:
            result = await schedule.set_briefing_schedule(USER_ID, wanted, "agent")

        assert result == wanted
        assert seams.store.schedule == wanted
        assert event["audit"] == [
            {
                "msg": "briefing schedule updated",
                "actor": USER_ID,
                "daily_enabled": False,
                "daily_days": DailyBriefDays.EVERY_DAY,
                "hour": 9,
                "weekly_enabled": True,
                "via": "agent",
            }
        ]
        assert _switched(seams.deactivate) == ["wf-daily_briefing"]
        capture.assert_called_once_with(
            UserId(USER_ID),
            SettingsBriefingScheduleUpdated(
                daily_enabled=False,
                daily_days="every_day",
                hour=9,
                daily_channels=["chat"],
                weekly_enabled=True,
                weekly_channels=["chat", "email"],
                via="agent",
            ),
        )

    async def test_the_inbox_desk_follows_the_brief_from_its_old_hour_to_its_new(
        self, seams: Seams, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        follow = AsyncMock()
        monkeypatch.setattr(schedule, "follow_the_brief", follow)

        await schedule.set_briefing_schedule(
            USER_ID, BriefingSchedule(daily=daily_brief(hour=10)), "settings"
        )

        follow.assert_awaited_once_with(USER_ID, "0 7 * * *", "0 9 * * *")

    async def test_an_unknown_user_fails_loud_and_reports_nothing(
        self, seams: Seams, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seams.user = None
        capture = MagicMock()
        monkeypatch.setattr(schedule, "capture", capture)

        with pytest.raises(AppError) as raised:
            await schedule.set_briefing_schedule(USER_ID, BriefingSchedule(), "settings")

        assert raised.value.status_code == 404
        assert raised.value.why == f"User {USER_ID} does not exist"

        capture.assert_not_called()
        seams.update.assert_not_awaited()
        assert seams.store == BriefingStateDocument(user_id=USER_ID)


class TestBriefingScheduleState:
    async def test_a_free_users_briefs_read_as_paused_for_the_plan(self, seams: Seams) -> None:
        seams.is_paid.return_value = False
        _user(
            seams,
            DEFAULT_QUIET_HOURS,
            briefs=BriefingSchedule(daily=daily_brief(days=DailyBriefDays.WEEKDAYS, hour=7)),
        )

        state = await schedule.briefing_schedule_state(USER_ID)

        assert state.paused_for_plan is True
        assert (state.daily.days, state.daily.hour) == (DailyBriefDays.WEEKDAYS, 7)
        seams.is_paid.assert_awaited_once_with(USER_ID)

    @pytest.mark.parametrize(
        ("briefs", "has_daily", "hour"),
        [(_WEEKDAYS, True, 10), (WEEKLY_ONLY, False, None)],
    )
    async def test_it_says_whether_a_daily_runs_and_the_time_it_really_lands(
        self, seams: Seams, briefs: BriefingSchedule, has_daily: bool, hour: int | None
    ) -> None:
        user = _user(seams, QuietHours(enabled=True, start_hour=0, end_hour=10), briefs=briefs)

        state = await schedule.briefing_schedule_state(user.id)

        lands_at = None if hour is None else time(hour, slot_minute(user.id))
        assert (state.has_daily_brief, state.daily_brief_lands_at) == (has_daily, lands_at)

    async def test_a_paying_users_briefs_run(self, seams: Seams) -> None:
        state = await schedule.briefing_schedule_state(_user(seams, DEFAULT_QUIET_HOURS).id)

        assert state.paused_for_plan is False

    async def test_briefs_switched_off_are_not_paused_whatever_the_plan(self, seams: Seams) -> None:
        seams.is_paid.return_value = False
        user = _user(seams, DEFAULT_QUIET_HOURS, briefs=NO_BRIEFS)

        assert (await schedule.briefing_schedule_state(user.id)).paused_for_plan is False


_NEXT_DAILY = datetime(2026, 10, 15, 1, 30, tzinfo=UTC)


def _next_runs(seams: Seams, *, daily_on: bool = True) -> None:
    daily = _workflow(DAILY_BRIEFING_WORKFLOW_KEY, "0 7 * * *", activated=daily_on)
    daily.trigger_config.next_run = _NEXT_DAILY
    weekly = _workflow(WEEKLY_DIGEST_WORKFLOW_KEY, _WEEKLY_CRON)
    weekly.trigger_config.next_run = datetime(2026, 10, 14, 13, 30, tzinfo=UTC)
    seams.find.return_value = [weekly, daily]


class TestTheNextDailyBrief:
    async def test_it_is_when_the_daily_briefs_workflow_next_runs(self, seams: Seams) -> None:
        _next_runs(seams)

        state = await schedule.briefing_schedule_state(_user(seams, DEFAULT_QUIET_HOURS).id)

        assert state.next_daily_brief_at == _NEXT_DAILY
        seams.find.assert_awaited_once_with(
            USER_ID, (DAILY_BRIEFING_WORKFLOW_KEY, WEEKLY_DIGEST_WORKFLOW_KEY)
        )

    async def test_there_is_none_while_the_daily_workflow_is_off(self, seams: Seams) -> None:
        _next_runs(seams, daily_on=False)

        state = await schedule.briefing_schedule_state(_user(seams, DEFAULT_QUIET_HOURS).id)

        assert state.next_daily_brief_at is None

    async def test_there_is_none_before_the_daily_workflow_is_provisioned(
        self, seams: Seams
    ) -> None:
        seams.find.return_value = [_workflow(WEEKLY_DIGEST_WORKFLOW_KEY, _WEEKLY_CRON)]

        state = await schedule.briefing_schedule_state(_user(seams, DEFAULT_QUIET_HOURS).id)

        assert state.next_daily_brief_at is None

    @pytest.mark.parametrize("briefs", [WEEKLY_ONLY, NO_BRIEFS], ids=["weekly_only", "off"])
    async def test_there_is_none_on_a_schedule_without_a_daily_brief(
        self, seams: Seams, briefs: BriefingSchedule
    ) -> None:
        _next_runs(seams)
        user = _user(seams, DEFAULT_QUIET_HOURS, briefs=briefs)

        assert (await schedule.briefing_schedule_state(user.id)).next_daily_brief_at is None

    async def test_there_is_none_while_the_briefs_wait_on_pro(self, seams: Seams) -> None:
        _next_runs(seams)
        seams.is_paid.return_value = False

        state = await schedule.briefing_schedule_state(_user(seams, DEFAULT_QUIET_HOURS).id)

        assert state.next_daily_brief_at is None


class TestTurningBriefsOff:
    @pytest.fixture
    def delivering(self, seams: Seams, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
        _user(seams, DEFAULT_QUIET_HOURS, briefs=NO_BRIEFS)
        on_brief = MagicMock(id="wf-digest", title="Digest")
        find = AsyncMock(return_value=[on_brief])
        monkeypatch.setattr(workflow_repository, "find_brief_delivery_for_user", find)
        return find

    async def test_each_brief_workflow_moves_to_its_chosen_delivery_and_the_move_is_reported(
        self, seams: Seams, delivering: MagicMock
    ) -> None:
        await schedule.set_briefing_schedule(
            USER_ID,
            NO_BRIEFS,
            "agent",
            workflow_deliveries={"wf-digest": WorkflowDelivery.SILENT},
        )

        delivering.assert_awaited_once_with(USER_ID)
        [call] = seams.update.await_args_list
        assert call.args[0] == "wf-digest"
        assert call.args[1].delivery is WorkflowDelivery.SILENT
        assert call.args[2] == USER_ID
        seams.capture.assert_any_call(
            UserId(USER_ID),
            SettingsBriefsOffResolved(moved_to_now=0, moved_to_silent=1, via="agent"),
        )

    async def test_weekly_only_moves_each_brief_workflow_to_tell_me_now(
        self, seams: Seams, delivering: MagicMock
    ) -> None:
        """With no daily brief to hold them, their results already went out at once."""
        await schedule.set_briefing_schedule(USER_ID, WEEKLY_ONLY, "settings")

        delivering.assert_awaited_once_with(USER_ID)
        moved = [call for call in seams.update.await_args_list if call.args[0] == "wf-digest"]
        assert [(call.args[1].delivery, call.args[2]) for call in moved] == [
            (WorkflowDelivery.NOW, USER_ID)
        ]
        captured = [call.args[1] for call in seams.capture.call_args_list]
        assert not [e for e in captured if isinstance(e, SettingsBriefsOffBlocked)]
        assert not [e for e in captured if isinstance(e, SettingsBriefsOffResolved)]

    async def test_daily_off_with_weekly_on_moves_brief_workflows_to_tell_me_now(
        self, seams: Seams, delivering: MagicMock
    ) -> None:
        wanted = BriefingSchedule(daily=daily_brief(enabled=False))

        await schedule.set_briefing_schedule(USER_ID, wanted, "settings")

        [moved] = [c for c in seams.update.await_args_list if c.args[0] == "wf-digest"]
        assert moved.args[1].delivery is WorkflowDelivery.NOW

    async def test_both_off_with_no_chosen_delivery_is_refused_and_nothing_is_stored(
        self, seams: Seams, delivering: MagicMock
    ) -> None:
        with pytest.raises(schedule.BriefDeliveryWorkflowsError):
            await schedule.set_briefing_schedule(USER_ID, NO_BRIEFS, "settings")

        assert seams.store.schedule == NO_BRIEFS
        seams.update.assert_not_awaited()

    async def test_a_schedule_that_keeps_the_daily_brief_leaves_brief_workflows_alone(
        self, seams: Seams, delivering: MagicMock
    ) -> None:
        await schedule.set_briefing_schedule(USER_ID, _WEEKDAYS, "settings")

        delivering.assert_not_awaited()

    async def test_a_brief_workflow_with_no_chosen_delivery_blocks_turning_briefs_off(
        self, seams: Seams, delivering: MagicMock
    ) -> None:
        with pytest.raises(schedule.BriefDeliveryWorkflowsError):
            await schedule.set_briefing_schedule(USER_ID, NO_BRIEFS, "settings")

        seams.update.assert_not_awaited()
        seams.capture.assert_called_once_with(
            UserId(USER_ID), SettingsBriefsOffBlocked(workflow_count=1, via="settings")
        )

    async def test_the_agent_turns_briefs_off_by_saying_where_the_workflows_go(
        self, seams: Seams, delivering: MagicMock
    ) -> None:
        """The tool could not say where they go, so off always refused a user with any."""
        await schedule.set_briefing_schedule(
            USER_ID, NO_BRIEFS, "agent", brief_workflows_to=WorkflowDelivery.SILENT
        )

        [call] = seams.update.await_args_list
        assert (call.args[0], call.args[1].delivery) == ("wf-digest", WorkflowDelivery.SILENT)

    async def test_the_refusal_names_each_workflow_and_what_to_do_about_it(
        self, seams: Seams, delivering: MagicMock
    ) -> None:
        delivering.return_value = [
            MagicMock(id="wf-a", title="Digest"),
            MagicMock(id="wf-b", title="Standup"),
        ]

        with pytest.raises(schedule.BriefDeliveryWorkflowsError) as raised:
            await schedule.set_briefing_schedule(USER_ID, NO_BRIEFS, "settings")

        error = raised.value
        assert error.message == "2 workflows send their results to your brief"
        assert error.why == "With briefs off, their results would go nowhere"
        assert error.fix == (
            "Set Digest, Standup to Tell me now or Don't notify me, then turn briefs off"
        )
        assert error.status_code == 409
        assert error.code == BRIEF_DELIVERY_WORKFLOWS_EXIST
        assert error.public == {
            "workflows": [{"id": "wf-a", "title": "Digest"}, {"id": "wf-b", "title": "Standup"}]
        }

    async def test_one_blocking_workflow_is_named_in_the_singular(
        self, seams: Seams, delivering: MagicMock
    ) -> None:
        with pytest.raises(schedule.BriefDeliveryWorkflowsError) as raised:
            await schedule.set_briefing_schedule(USER_ID, NO_BRIEFS, "settings")

        assert raised.value.message == "1 workflow sends its results to your brief"

    async def test_a_workflow_that_vanished_mid_move_fails_loud(
        self, seams: Seams, delivering: MagicMock
    ) -> None:
        seams.update.return_value = None

        with pytest.raises(
            LookupError, match="^Workflow wf-digest vanished while it was moved off the brief$"
        ):
            await schedule.set_briefing_schedule(
                USER_ID,
                NO_BRIEFS,
                "settings",
                workflow_deliveries={"wf-digest": WorkflowDelivery.NOW},
            )

    async def test_the_report_counts_the_workflows_moved_to_each_delivery(
        self, seams: Seams, delivering: MagicMock
    ) -> None:
        delivering.return_value = [
            MagicMock(id="wf-a", title="A"),
            MagicMock(id="wf-b", title="B"),
            MagicMock(id="wf-c", title="C"),
        ]

        await schedule.set_briefing_schedule(
            USER_ID,
            NO_BRIEFS,
            "settings",
            workflow_deliveries={
                "wf-a": WorkflowDelivery.NOW,
                "wf-b": WorkflowDelivery.NOW,
                "wf-c": WorkflowDelivery.SILENT,
            },
        )

        seams.capture.assert_any_call(
            UserId(USER_ID),
            SettingsBriefsOffResolved(moved_to_now=2, moved_to_silent=1, via="settings"),
        )
