"""The last_active_at backfill: a dry run writes nothing, and --apply only ever moves a user forward."""

from datetime import UTC, datetime

import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.constants.chat import ConversationSource
from app.constants.llm import BackgroundCostChannel, CostChannel
from app.db.repositories.llm_calls import llm_calls_repository
from app.db.repositories.users import user_repository
from app.models.llm_call_models import LLMCallDocument
from scripts import backfill_last_active_at as backfill

BEHIND = "64f1c0ffee0000000000aaa1"
AHEAD = "64f1c0ffee0000000000aaa2"
BEHIND_LAST_ACTIVE = datetime(2026, 10, 1, tzinfo=UTC)
AHEAD_LAST_ACTIVE = datetime(2026, 11, 20, tzinfo=UTC)
LATEST_METERED_DAY = datetime(2026, 11, 15, tzinfo=UTC)


@pytest.fixture
async def usage(make_user: MakeUser) -> None:
    """Seed one user behind their latest request day (a later workflow run does not count) and one ahead of it."""
    for user_id in (BEHIND, AHEAD):
        await make_user(user_id)
    await user_repository.set_last_active(BEHIND, BEHIND_LAST_ACTIVE)
    await user_repository.set_last_active(AHEAD, AHEAD_LAST_ACTIVE)
    for user_id, day, channel in (
        (BEHIND, datetime(2026, 11, 15, 9, tzinfo=UTC), ConversationSource.WEB),
        (BEHIND, datetime(2026, 11, 10, 9, tzinfo=UTC), ConversationSource.TELEGRAM),
        (BEHIND, datetime(2026, 11, 18, 9, tzinfo=UTC), BackgroundCostChannel.WORKFLOW),
        (AHEAD, datetime(2026, 11, 1, 9, tzinfo=UTC), ConversationSource.WEB),
    ):
        await llm_calls_repository.create(_call(user_id, day, channel))


def _call(user_id: str, at: datetime, channel: CostChannel) -> LLMCallDocument:
    return LLMCallDocument(
        created_at=at,
        user_id=user_id,
        agent_name="comms_agent",
        background=False,
        charge_to_budget=True,
        model_requested="deepseek/deepseek-v4-flash",
        input_tokens=10,
        output_tokens=2,
        cost_source="table",
        channel=channel,
    )


async def _last_active(user_id: str) -> datetime | None:
    dates = await user_repository.get_activity_dates(user_id)
    assert dates is not None
    return dates.last_active_at


@pytest.mark.usefixtures("usage")
async def test_a_dry_run_counts_the_users_behind_and_writes_nothing() -> None:
    assert await backfill.backfill(apply=False) == 1

    assert await _last_active(BEHIND) == BEHIND_LAST_ACTIVE
    assert await _last_active(AHEAD) == AHEAD_LAST_ACTIVE


@pytest.mark.usefixtures("usage")
async def test_apply_raises_only_the_users_behind_to_their_latest_metered_day() -> None:
    assert await backfill.backfill(apply=True) == 1

    assert await _last_active(BEHIND) == LATEST_METERED_DAY
    assert await _last_active(AHEAD) == AHEAD_LAST_ACTIVE
    assert await backfill.backfill(apply=True) == 0
