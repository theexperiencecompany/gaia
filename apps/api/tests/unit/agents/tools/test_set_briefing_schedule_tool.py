"""set_briefing_schedule: the agent's lever on which briefs come and where, through the real tool."""

from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.tools import account_tools
from app.constants.briefing import BriefChannel, DailyBriefDays
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.briefing_state import briefing_state_repository
from app.models.brief_settings_models import (
    BriefingSchedule,
)
from app.models.user_models import UserDocument
from app.services.briefing.schedule import BriefDeliveryWorkflowsError
from app.workers.brief_slots import slot_minute
from tests.brief_schedule_helpers import NO_BRIEFS, WEEKLY_ONLY, daily_brief, weekly_brief
from tests.briefing_helpers import briefs_on
from tests.factories import make_user_id
from tests.helpers import captured_wide_event, last_await

MODULE = "app.agents.tools.account_tools"
USER_ID = make_user_id()
CONFIG = RunnableConfig(metadata={"user_id": USER_ID})
MINUTE = f"{slot_minute(USER_ID):02d}"


@pytest.fixture(autouse=True)
def paid():
    with patch("app.services.briefing.schedule.is_paid", new=AsyncMock(return_value=True)) as mock:
        yield mock


@pytest.fixture(autouse=True)
def stored():
    with patch.object(briefing_state_repository, "state_for", new=briefs_on()) as mock:
        yield mock


@pytest.fixture(autouse=True)
def user():
    with patch(
        f"{MODULE}.require_user",
        new=AsyncMock(return_value=UserDocument(email="user@example.com", id=USER_ID)),
    ) as mock:
        yield mock


def _setter(stored: BriefingSchedule) -> AsyncMock:
    return AsyncMock(return_value=stored)


@pytest.mark.unit
class TestSetBriefingSchedule:
    async def test_it_sets_the_days_and_hour_and_confirms_what_changed(
        self, user: AsyncMock
    ) -> None:
        schedule = BriefingSchedule(daily=daily_brief(days=DailyBriefDays.WEEKDAYS, hour=9))
        setter = _setter(schedule)
        with patch(f"{MODULE}.briefing_schedule.set_briefing_schedule", new=setter):
            async with captured_wide_event() as event:
                result = await account_tools.set_briefing_schedule.ainvoke(
                    {"daily_days": "weekdays", "hour": 9}, config=CONFIG
                )

        setter.assert_awaited_once_with(USER_ID, schedule, "agent", brief_workflows_to=None)
        user.assert_awaited_once_with(USER_ID)
        assert result == (
            f"Briefing schedule updated: a daily brief Monday to Friday at 9:{MINUTE} AM, "
            f"plus the weekly digest on Sunday at 5:{MINUTE} PM."
        )
        assert (event["tool"], event["surface"]) == (
            {"name": "set_briefing_schedule", "action": "mutate"},
            {"area": "briefing"},
        )

    async def test_a_free_user_is_told_the_briefs_stay_paused_until_pro(
        self, paid: AsyncMock
    ) -> None:
        paid.return_value = False
        setter = _setter(BriefingSchedule(daily=daily_brief(hour=9)))
        with patch(f"{MODULE}.briefing_schedule.set_briefing_schedule", new=setter):
            result = await account_tools.set_briefing_schedule.ainvoke({"hour": 9}, config=CONFIG)

        assert result == (
            f"Briefing schedule updated: a daily brief every day at 9:{MINUTE} AM, plus the "
            f"weekly digest on Sunday at 5:{MINUTE} PM. None of these run yet: briefs on a schedule need Pro, "
            "and the user is on the free plan."
        )
        paid.assert_awaited_once_with(USER_ID)

    async def test_the_weekly_digests_channels_are_set_apart_from_the_daily_briefs(self) -> None:
        stored = BriefingSchedule(daily=daily_brief(channels=[BriefChannel.EMAIL]))
        setter = _setter(stored)
        with (
            patch.object(briefing_state_repository, "state_for", new=briefs_on(stored)),
            patch(f"{MODULE}.briefing_schedule.set_briefing_schedule", new=setter),
        ):
            await account_tools.set_briefing_schedule.ainvoke(
                {"weekly_channels": ["chat"]}, config=CONFIG
            )

        assert last_await(setter).args[1] == BriefingSchedule(
            daily=daily_brief(channels=[BriefChannel.EMAIL]),
            weekly=weekly_brief(channels=[BriefChannel.CHAT]),
        )

    async def test_only_the_values_named_change_and_the_rest_stay_as_stored(self) -> None:
        stored = BriefingSchedule(
            daily=daily_brief(hour=10, channels=[BriefChannel.EMAIL]),
            weekly=weekly_brief(channels=[BriefChannel.CHAT]),
        )
        setter = _setter(stored)
        with (
            patch.object(briefing_state_repository, "state_for", new=briefs_on(stored)),
            patch(f"{MODULE}.briefing_schedule.set_briefing_schedule", new=setter),
        ):
            await account_tools.set_briefing_schedule.ainvoke(
                {"weekly_enabled": False, "daily_channels": ["email", "chat"]}, config=CONFIG
            )

        sent = last_await(setter).args[1]
        assert sent == BriefingSchedule(
            daily=daily_brief(hour=10, channels=[BriefChannel.EMAIL, BriefChannel.CHAT]),
            weekly=weekly_brief(enabled=False, channels=[BriefChannel.CHAT]),
        )

    async def test_switching_the_daily_brief_off_leaves_only_the_weekly_digest(self) -> None:
        setter = _setter(WEEKLY_ONLY)
        with patch(f"{MODULE}.briefing_schedule.set_briefing_schedule", new=setter):
            result = await account_tools.set_briefing_schedule.ainvoke(
                {"daily_enabled": False}, config=CONFIG
            )

        assert last_await(setter).args[1] == WEEKLY_ONLY
        assert result.endswith(
            f"only the weekly digest on Sunday at 5:{MINUTE} PM, no daily brief."
        )

    async def test_turning_briefs_off_says_where_the_brief_workflows_go(self) -> None:
        setter = _setter(NO_BRIEFS)
        with patch(f"{MODULE}.briefing_schedule.set_briefing_schedule", new=setter):
            await account_tools.set_briefing_schedule.ainvoke(
                {"daily_enabled": False, "weekly_enabled": False, "brief_workflows_to": "now"},
                config=CONFIG,
            )

        assert last_await(setter).args[1] == NO_BRIEFS
        assert last_await(setter).kwargs["brief_workflows_to"] is WorkflowDelivery.NOW

    async def test_off_without_a_place_for_them_comes_back_as_what_to_ask(self) -> None:
        refused = BriefDeliveryWorkflowsError([MagicMock(id="wf-1", title="Digest")])
        with patch(
            f"{MODULE}.briefing_schedule.set_briefing_schedule",
            new=AsyncMock(side_effect=refused),
        ):
            result = await account_tools.set_briefing_schedule.ainvoke(
                {"daily_enabled": False, "weekly_enabled": False}, config=CONFIG
            )

        assert result == f"Error: {refused.message} Fix: {refused.fix}"

    async def test_an_unknown_days_value_is_refused_before_anything_changes(self) -> None:
        with (
            patch(f"{MODULE}.briefing_schedule.set_briefing_schedule", new=AsyncMock()) as setter,
            pytest.raises(ValueError, match="daily_days"),
        ):
            await account_tools.set_briefing_schedule.ainvoke(
                {"daily_days": "hourly"}, config=CONFIG
            )

        setter.assert_not_awaited()
