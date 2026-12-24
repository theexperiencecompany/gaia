"""How the brief tasks run: the pipeline, the line a failure leaves, and what the daily one lets go."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.briefing import (
    BRIEFING_RUN_SUMMARIES,
    DAILY_BRIEFING_TASK_KEY,
    WEEKLY_DIGEST_TASK_KEY,
    BriefingKind,
    BriefingRunOutcome,
)
from app.models.user_models import UserDocument
from app.services.system_workflows.definitions import briefing_runs
from app.services.system_workflows.definitions.briefing_runs import BRIEFING_RUNS
from tests.factories import make_user_id
from tests.helpers import captured_wide_event

pytestmark = pytest.mark.unit

USER = UserDocument(email="user@example.com", id=make_user_id())


class _Seams:
    def __init__(self) -> None:
        self.run = AsyncMock(return_value=BriefingRunOutcome.SENT)
        self.release = AsyncMock()
        self.tell = AsyncMock()
        self.users = {USER.id: USER}


@pytest.fixture
def seams() -> Iterator[_Seams]:
    made = _Seams()
    with (
        patch.object(briefing_runs, "run_brief", made.run),
        patch.object(briefing_runs, "release_after_daily_run", made.release),
        patch.object(briefing_runs, "tell_brief_failed", made.tell),
        patch.object(
            briefing_runs.user_repository, "get", AsyncMock(side_effect=lambda i: made.users.get(i))
        ),
    ):
        yield made


async def test_the_daily_brief_runs_then_lets_go_what_waited_for_it(seams: _Seams) -> None:
    async with captured_wide_event() as event:
        said = await BRIEFING_RUNS[DAILY_BRIEFING_TASK_KEY](USER.id)

    assert said == BRIEFING_RUN_SUMMARIES[BriefingRunOutcome.SENT]
    seams.run.assert_awaited_once_with(USER.id, BriefingKind.DAILY)
    seams.release.assert_awaited_once_with(USER.id, BriefingRunOutcome.SENT)
    assert event["briefing"] == {"outcome": "sent"}


async def test_the_weekly_digest_carries_nothing_that_waited(seams: _Seams) -> None:
    seams.run.return_value = BriefingRunOutcome.DORMANT

    said = await BRIEFING_RUNS[WEEKLY_DIGEST_TASK_KEY](USER.id)

    assert said == BRIEFING_RUN_SUMMARIES[BriefingRunOutcome.DORMANT]
    seams.run.assert_awaited_once_with(USER.id, BriefingKind.WEEKLY)
    seams.release.assert_not_awaited()


async def test_a_daily_brief_that_fails_is_told_once_and_still_fails(seams: _Seams) -> None:
    seams.run.side_effect = RuntimeError("no model answered")

    with pytest.raises(RuntimeError, match="no model answered"):
        await BRIEFING_RUNS[DAILY_BRIEFING_TASK_KEY](USER.id)

    seams.tell.assert_awaited_once_with(USER, BriefingKind.DAILY)
    seams.release.assert_not_awaited()


@pytest.mark.parametrize(
    ("key", "user_id"),
    [(WEEKLY_DIGEST_TASK_KEY, USER.id), (DAILY_BRIEFING_TASK_KEY, make_user_id())],
    ids=["a digest", "a user who is gone"],
)
async def test_a_failure_nobody_waits_for_is_told_to_nobody(
    seams: _Seams, key: str, user_id: str
) -> None:
    seams.run.side_effect = RuntimeError("no model answered")

    with pytest.raises(RuntimeError, match="no model answered"):
        await BRIEFING_RUNS[key](user_id)

    seams.tell.assert_not_awaited()
