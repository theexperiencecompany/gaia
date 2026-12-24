"""What the brief looks back on: the last brief's plan against what finished, and briefs left unread.

The briefing, task and run repositories and the activity read are the faked seams.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from tests.briefing_factories import make_brief_item, make_briefing_payload
from tests.briefing_helpers import user_clock
from tests.factories import make_brief_task, make_task_run, make_user_id
from tests.helpers import last_await

from app.constants.briefing import WINBACK_THRESHOLD, BriefingKind
from app.constants.task_work import TaskCompleter
from app.db.repositories.briefings import briefing_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.tasks import task_repository
from app.models.brief_document_models import BriefingModel
from app.models.brief_payload_models import BriefingMood
from app.models.brief_task_models import BriefTask
from app.models.task_models import TaskRunDocument
from app.models.user_models import UserDocument
from app.models.workflow_execution_models import WorkflowExecutionStatus
from app.services.briefing import wind_down
from app.services.briefing.lookback import (
    Lookback,
    compute_winback_state,
    format_lookback_block,
    lookback_since,
)
from app.services.briefing.work import BriefReads, CompletedWork

USER_ID = make_user_id()
# Tuesday 13 Oct 2026, 09:00 in Kolkata.
CLOCK = user_clock("Asia/Kolkata", date(2026, 10, 13), 9)
_WINBACK_USER = UserDocument(email="user@example.com", id=USER_ID)


async def _lookback(last: BriefingModel | None, since: datetime, *done: BriefTask) -> str:
    """Look back over what was done, each task finished right at the cutoff it was read from."""
    finished = [task.model_copy(update={"completed_at": since}) for task in done]
    reads = BriefReads(completed=CompletedWork.of(finished), open_tracked=[], open_own=[])
    return await format_lookback_block(USER_ID, reads, Lookback(last, since), CLOCK)


def _brief(mood: BriefingMood, *, items: list[str] | None = None) -> BriefingModel:
    return BriefingModel(
        user_id=USER_ID,
        date=date(2026, 10, 12),
        payload=make_briefing_payload(
            date="2026-10-12",
            mood=mood,
            sections=[
                {"numeral": "I", "title": "T", "items": [make_brief_item(t) for t in items or []]}
            ],
        ),
        created_at=datetime(2026, 10, 12, 8, tzinfo=UTC),
    )


def _sent_days_ago(brief: BriefingModel, days: int) -> BriefingModel:
    brief.created_at = datetime(2026, 10, 12, 8, tzinfo=UTC) - timedelta(days=days)
    return brief


def _run(task_id: str, status: WorkflowExecutionStatus, summary: str | None) -> TaskRunDocument:
    return make_task_run(
        id=f"run-{task_id}",
        task_id=task_id,
        user_id=USER_ID,
        status=status,
        started_at=datetime(2026, 10, 13, tzinfo=UTC),
        summary=summary,
    )


class TestFormatLookbackBlock:
    @pytest.fixture
    def runs(self, monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
        read = AsyncMock(return_value=[])
        monkeypatch.setattr(task_run_repository, "of_user_since", read)
        monkeypatch.setattr(
            task_repository,
            "titles",
            AsyncMock(
                side_effect=lambda user, ids: {i: f"Task {i}" for i in ids if user == USER_ID}
            ),
        )
        return read

    async def test_the_whole_block_reads_plan_then_done_then_runs(self, runs: AsyncMock) -> None:
        done = [
            make_brief_task("Deck", "gaia-tracked", completed_by=TaskCompleter.GAIA),
            make_brief_task("", "gaia-tracked", id="9c0abe51c6e6655d81de2d04"),
            make_brief_task("Gym"),
            make_brief_task("", id="0012a3fa000c5dc26ee658c3"),
            # Audit: GAIA's tracked work the user closed, or an event closed, read "GAIA finished".
            make_brief_task("Pay Acme", "gaia-tracked", completed_by=TaskCompleter.USER),
            make_brief_task("Sam's yes", "gaia-tracked", completed_by=TaskCompleter.TRIGGER),
            make_brief_task("Old lead", "gaia-tracked", completed_by=TaskCompleter.SYSTEM),
        ]
        # The run that finished the deck is already told as done.
        runs.return_value = [
            _run("mail", "success", "3 drafts"),
            _run("sync", "failed", None),
            _run(done[0].id, "success", "Deck is ready"),
        ]
        since = datetime(2026, 10, 13, tzinfo=UTC)
        yesterday = _brief(BriefingMood.CLEAR, items=["Finish the deck", "Book flights"])
        yesterday.created_at = since

        block = await _lookback(yesterday, since, *done)

        assert block == (
            # Audit: it said the user was told GAIA would "focus on" every item, done or not.
            "Your last brief, yesterday, told the user about:\n"
            "- note: Finish the deck\n"
            "- note: Book flights\n\n"
            "Actually completed since then:\n"
            "- GAIA finished: Deck\n"
            "- The user finished: Gym\n"
            "- The user finished: untitled\n"
            "- The user finished: Pay Acme\n"
            "- Closed (who closed it is not recorded): untitled\n"
            "- Closed when an event it watched fired: Sam's yes\n\n"
            "Runs of the tasks GAIA does since then:\n"
            "- Task mail [success]: 3 drafts\n"
            "- Task sync [failed]"
        )
        assert last_await(runs).args == (USER_ID, since)
        assert last_await(runs).kwargs == {"limit": 20}

    async def test_a_first_look_back_with_nothing_done_says_both_plainly(
        self, runs: AsyncMock
    ) -> None:
        block = await _lookback(None, datetime.now(UTC))

        assert block == (
            "No prior briefing — this is the first look-back.\n\n"
            "Nothing was completed since the last briefing."
        )

    async def test_only_the_users_own_completions_still_count_as_done(
        self, runs: AsyncMock
    ) -> None:
        block = await _lookback(None, datetime.now(UTC), make_brief_task("Gym"))

        assert block.endswith("Actually completed since then:\n- The user finished: Gym")

    async def test_a_brief_days_ago_is_named_by_its_day_not_as_yesterday(
        self, runs: AsyncMock
    ) -> None:
        friday = _brief(BriefingMood.CLEAR, items=["Finish the deck"])
        friday.date = date(2026, 10, 9)

        block = await _lookback(friday, friday.created_at)

        assert block.startswith(
            "Your last brief, on Friday Oct 9, told the user about:\n- note: Finish the deck"
        )
        assert "Yesterday" not in block

    async def test_a_brief_older_than_the_look_back_is_named_but_not_quoted(
        self, runs: AsyncMock
    ) -> None:
        old = _brief(BriefingMood.CLEAR, items=["Finish the deck"])
        old.date = date(2026, 9, 20)
        old.created_at = datetime(2026, 9, 20, 2, tzinfo=UTC)
        since = lookback_since(CLOCK, old)

        block = await _lookback(old, since)

        assert since == CLOCK.day_start(days_ago=7)
        assert block.startswith("The last brief went out on Sunday Sep 20, over 7 days ago")
        assert "Finish the deck" not in block


class TestLookbackSince:
    def test_with_no_brief_before_it_starts_at_yesterdays_midnight(self) -> None:
        assert lookback_since(CLOCK, None) == CLOCK.day_start(days_ago=1)

    def test_it_starts_when_the_last_brief_went_out(self) -> None:
        friday = _brief(BriefingMood.CLEAR)
        friday.created_at = datetime(2026, 10, 9, 2, 30, tzinfo=UTC)

        assert lookback_since(CLOCK, friday) == friday.created_at


class TestComputeWinbackState:
    @pytest.fixture
    def briefs(self, monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
        listing = AsyncMock(return_value=[])
        monkeypatch.setattr(briefing_repository, "list_recent", listing)
        return listing

    @pytest.fixture
    def last_active(self, monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
        read = AsyncMock(return_value=None)
        monkeypatch.setattr(wind_down, "latest_activity_since", read)
        return read

    async def test_the_last_ten_daily_briefs_are_read_and_each_ack_checked_for_this_user(
        self, briefs: AsyncMock, last_active: AsyncMock
    ) -> None:
        briefs.return_value = [_brief(BriefingMood.CLEAR)]

        await compute_winback_state(_WINBACK_USER)

        briefs.assert_awaited_once_with(USER_ID, limit=10, kind=BriefingKind.DAILY)
        assert last_await(last_active).args[0] == USER_ID

    async def test_no_briefs_is_not_winback(
        self, briefs: AsyncMock, last_active: AsyncMock
    ) -> None:
        state = await compute_winback_state(_WINBACK_USER)

        assert (state.unacknowledged, state.is_winback, state.should_back_off) == (0, False, False)
        assert state.last_was_winback is False
        last_active.assert_not_awaited()

    async def test_ignored_briefs_up_to_the_threshold_flip_to_winback(
        self, briefs: AsyncMock, last_active: AsyncMock
    ) -> None:
        briefs.return_value = [
            _sent_days_ago(_brief(BriefingMood.CLEAR), d) for d in range(WINBACK_THRESHOLD)
        ]

        state = await compute_winback_state(_WINBACK_USER)

        assert state.unacknowledged == WINBACK_THRESHOLD
        assert state.is_winback
        assert not state.should_back_off

    async def test_activity_after_a_brief_acknowledges_it(
        self, briefs: AsyncMock, last_active: AsyncMock
    ) -> None:
        briefs.return_value = [
            _sent_days_ago(_brief(BriefingMood.CLEAR), d) for d in range(WINBACK_THRESHOLD + 1)
        ]
        # Active between the second-newest brief and the newest one.
        last_active.return_value = datetime(2026, 10, 11, 9, tzinfo=UTC)

        state = await compute_winback_state(_WINBACK_USER)

        assert state.unacknowledged == 1
        assert not state.is_winback

    async def test_last_activity_is_read_once_from_the_oldest_brief(
        self, briefs: AsyncMock, last_active: AsyncMock
    ) -> None:
        briefs.return_value = [_sent_days_ago(_brief(BriefingMood.CLEAR), d) for d in range(5)]

        await compute_winback_state(_WINBACK_USER)

        last_active.assert_awaited_once_with(USER_ID, datetime(2026, 10, 8, 8, tzinfo=UTC))

    async def test_a_sent_winback_that_is_still_ignored_backs_off(
        self, briefs: AsyncMock, last_active: AsyncMock
    ) -> None:
        briefs.return_value = [_brief(BriefingMood.WINBACK)] + [
            _sent_days_ago(_brief(BriefingMood.CLEAR), d + 1) for d in range(WINBACK_THRESHOLD)
        ]

        state = await compute_winback_state(_WINBACK_USER)

        assert state.should_back_off

    async def test_naive_created_at_is_read_as_utc(
        self, briefs: AsyncMock, last_active: AsyncMock
    ) -> None:
        brief = _brief(BriefingMood.CLEAR)
        brief.created_at = datetime(2026, 10, 12, 8)
        briefs.return_value = [brief]
        last_active.return_value = datetime(2026, 10, 12, 8, tzinfo=UTC)

        state = await compute_winback_state(_WINBACK_USER)

        assert last_await(last_active).args[1] == datetime(2026, 10, 12, 8, tzinfo=UTC)
        assert state.unacknowledged == 0
