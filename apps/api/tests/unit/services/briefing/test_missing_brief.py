"""Results can wait for a brief only where there is a daily brief to carry them."""

from unittest.mock import AsyncMock, patch

import pytest
from tests.brief_schedule_helpers import make_schedule
from tests.factories import make_user_id

from app.constants.error_codes import BRIEFS_OFF
from app.constants.tasks import TaskDelivery
from app.db.repositories.briefing_state import briefing_state_repository
from app.models.briefing_state_models import BriefingStateDocument
from app.services.briefing.errors import BriefsOffError, refuse_a_missing_brief

pytestmark = pytest.mark.unit

USER = make_user_id()


async def _refuse(delivery: TaskDelivery | None, *, daily: bool) -> None:
    stored = {USER: BriefingStateDocument(user_id=USER, schedule=make_schedule(daily=daily))}
    state_for = AsyncMock(side_effect=lambda user_id: stored[user_id])
    with patch.object(briefing_state_repository, "state_for", state_for):
        await refuse_a_missing_brief(USER, delivery)


async def test_a_result_for_the_brief_of_a_user_who_gets_none_is_refused_saying_what_to_do() -> (
    None
):
    with pytest.raises(BriefsOffError) as refused:
        await _refuse(TaskDelivery.BRIEF, daily=False)

    assert (refused.value.status_code, refused.value.code) == (409, BRIEFS_OFF)
    assert "turn on daily briefs in Settings" in str(refused.value.fix)


@pytest.mark.parametrize(
    ("delivery", "daily"),
    [
        (TaskDelivery.BRIEF, True),
        (TaskDelivery.NOW, False),
        (TaskDelivery.SILENT, False),
        (None, False),
    ],
)
async def test_everything_else_is_let_through(delivery: TaskDelivery | None, daily: bool) -> None:
    await _refuse(delivery, daily=daily)
