"""What GAIA is working on and what got done: the user's tracked work, and their week counted.

Pure code over tasks already read.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from tests.briefing_helpers import user_clock
from tests.factories import make_brief_task
from tests.helpers import local_timezone

from app.constants.briefing import WEEK_LIST_LIMIT
from app.constants.task_work import TaskCompleter
from app.constants.tasks import TaskFlag, TaskNeed
from app.models.brief_payload_models import BriefingEvent
from app.models.brief_task_models import BriefTask
from app.services.briefing.work import (
    BriefReads,
    CompletedWork,
    Finish,
    OpenSubjects,
    TrackedWork,
    count_week,
)

CUTOFF = datetime(2026, 10, 13, tzinfo=UTC)
CLOCK = user_clock("Asia/Kolkata", date(2026, 10, 14), 7)


def _tracked(*open_tasks: BriefTask, done: Sequence[BriefTask] = ()) -> TrackedWork:
    reads = BriefReads(
        completed=CompletedWork.of(list(done)), open_tracked=list(open_tasks), open_own=[]
    )
    return reads.tracked_work(CUTOFF)


def _by_owner(docs: list[BriefTask]) -> CompletedWork:
    """Credit each completion to GAIA when tracked, else to the user, keeping their order."""
    return CompletedWork(
        [Finish(d, TaskCompleter.GAIA if d.is_gaia else TaskCompleter.USER) for d in docs]
    )


class TestTrackedWork:
    """What a brief makes of the tasks read; tests/contracts proves the read on real rows."""

    def test_only_what_gaia_or_an_event_closed_since_the_cutoff_is_gaias_work(self) -> None:
        def done(title: str, *labels: str, at: datetime = CUTOFF, **fields: Any) -> BriefTask:
            return make_brief_task(title, *labels, completed_at=at, **fields)

        work = _tracked(
            done=[
                done("Research", "gaia-tracked"),
                done("Groceries"),
                done("Flights", "gaia-tracked", completed_by=TaskCompleter.USER),
                done("Sam's yes", "gaia-tracked", completed_by=TaskCompleter.TRIGGER),
                done("Before", "gaia-tracked", at=CUTOFF - timedelta(seconds=1)),
            ]
        )

        assert [d.title for d in work.completed] == ["Research", "Sam's yes"]
        assert not work.is_empty

    def test_open_tasks_are_sorted_by_what_they_need(self) -> None:
        work = _tracked(
            make_brief_task("Sync", "gaia-tracked", "failed"),
            make_brief_task("Deck", "gaia-tracked", TaskFlag.NEEDS_REPLY),
            make_brief_task("Card declined", "gaia-tracked", TaskFlag.ACTION_NEEDED),
            make_brief_task("Add the call", "gaia-tracked", "waiting-for-approval"),
            make_brief_task("Notion", "gaia-tracked", needs=TaskNeed.QUESTION),
            # The reply they owe is worth more than the run that broke on it.
            make_brief_task("Both", "gaia-tracked", "failed", TaskFlag.NEEDS_REPLY),
            make_brief_task("Offer", "gaia-tracked", TaskFlag.WAITING_FOR_REPLY),
        )

        assert [d.title for d in work.failed] == ["Sync"]
        assert [d.title for d in work.running] == ["Offer"]
        assert [d.title for d in work.blocked] == [
            "Deck",
            "Card declined",
            "Add the call",
            "Notion",
            "Both",
        ]

    def test_the_open_totals_count_past_the_read_limit_each_subject_once(self) -> None:
        """Regression: 35 running todos were voiced as 20, the read's limit."""
        running = [make_brief_task(f"Research {i}", "gaia-tracked") for i in range(35)]
        waiting = [
            make_brief_task(
                "Approve the MSA", "gaia-tracked", "waiting-for-approval", id=f"msa-{n}"
            )
            for n in range(2)
        ]

        work = _tracked(*running, *waiting)

        assert len(work.running) == 20
        assert work.open_subjects == OpenSubjects(running=35, blocked=1, failed=0)


class TestCountWeek:
    def test_the_week_is_counted_monday_to_sunday_by_owner(self) -> None:
        tz = ZoneInfo("Asia/Kolkata")

        def done(title: str, local: str, *labels: str) -> BriefTask:
            at = datetime.fromisoformat(local).replace(tzinfo=tz).astimezone(UTC)
            return make_brief_task(title, *labels, completed_at=at)

        # Newest completion first, as list_completed_since returns them.
        completed = _by_owner(
            [
                done("64cecb8a6ef3f808e1ce6938", "2026-10-18T09:00", "gaia-tracked"),
                done("Deck", "2026-10-12T10:00", "gaia-tracked"),
                done("Gym", "2026-10-12T23:30"),
            ]
        )
        clock = user_clock("Asia/Kolkata", date(2026, 10, 18), 17)

        week = count_week(clock, completed, [])

        assert [(d.you, d.gaia) for d in week.days] == [
            (1, 1),
            (0, 0),
            (0, 0),
            (0, 0),
            (0, 0),
            (0, 0),
            (0, 1),
        ]
        assert clock.this_week().start == datetime(2026, 10, 11, 18, 30, tzinfo=UTC)

    def test_each_completion_counts_on_its_local_day_and_odd_rows_are_skipped(self) -> None:
        tz = ZoneInfo("Pacific/Kiritimati")
        # Each skipped row comes before a counted one, so a skip that stopped the walk shows.
        closed = make_brief_task(
            "Closed by an event", completed_at=datetime(2026, 10, 12, 9, tzinfo=tz)
        )
        counted = _by_owner(
            [
                make_brief_task("Next week", completed_at=datetime(2026, 10, 19, 1, tzinfo=tz)),
                make_brief_task(
                    "64cecb8a6ef3f808e1ce6938",
                    "gaia-tracked",
                    completed_at=datetime(2026, 10, 13, 2, tzinfo=tz),
                ),
                make_brief_task("Never"),
                make_brief_task(
                    "Brief", "gaia-tracked", completed_at=datetime(2026, 10, 12, 23, tzinfo=tz)
                ),
                make_brief_task("Gym", completed_at=datetime(2026, 10, 12, 20, tzinfo=tz)),
                make_brief_task("Run", completed_at=datetime(2026, 10, 12, 10, tzinfo=UTC)),
            ]
        )
        completed = CompletedWork([Finish(closed, TaskCompleter.TRIGGER), *counted.finished])
        clock = user_clock("Pacific/Kiritimati", date(2026, 10, 14), 12)

        # The server's own zone never moves a completion off its user's local day.
        with local_timezone("Asia/Kolkata"):
            week = count_week(clock, completed, [])

        assert [(d.you, d.gaia) for d in week.days][:2] == [(1, 1), (1, 1)]
        assert clock.this_week().start.tzinfo is UTC

    def test_two_on_one_day_count_twice(self) -> None:
        at = datetime(2026, 10, 12, 10, tzinfo=ZoneInfo("Asia/Kolkata"))
        docs = [
            make_brief_task("a", completed_at=at),
            make_brief_task("b", completed_at=at),
            make_brief_task("c", "gaia-tracked", completed_at=at),
            make_brief_task("d", "gaia-tracked", completed_at=at),
        ]
        week = count_week(CLOCK, _by_owner(docs), [])

        assert (week.days[0].you, week.days[0].gaia) == (2, 2)

    def test_the_week_ahead_is_the_next_seven_days_capped(self) -> None:
        events = [
            BriefingEvent(date="2026-10-15", title=f"E{i}") for i in range(WEEK_LIST_LIMIT + 1)
        ]
        week = count_week(CLOCK, CompletedWork(), events)

        assert week.ahead == events[:WEEK_LIST_LIMIT]
