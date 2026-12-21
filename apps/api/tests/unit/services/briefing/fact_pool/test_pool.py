"""The fact pool built for one user across every producer, and laid out as the composition reads it.

Faked seams: the repository reads the pool makes. Every producer runs for real.
"""

from dataclasses import replace
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from tests.briefing_helpers import user_clock
from tests.factories import make_todo, make_user_id

from app.agents.prompts.brief_fact_prompts import CALENDAR_UNAVAILABLE, NO_CALENDAR_CONNECTED
from app.constants.briefing import (
    BRIEF_GROUP_LINES_CHARS,
    BRIEF_GROUP_TITLES_CHARS,
    BRIEFING_RHYTHM_WORKFLOW_KEYS,
    BriefAction,
    BriefOutcome,
)
from app.constants.desk_buckets import DeskBucket
from app.constants.integrations import ReadReason
from app.constants.todos import GAIA_TRACKED_LABEL, TodoCompleter
from app.db.repositories.email_verdicts import email_verdict_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.workflow_executions import workflow_executions_repository
from app.db.repositories.workflows import workflow_repository
from app.models.brief_candidate_models import BriefCandidate, CandidateOrigin, MustShowReason
from app.models.brief_item_models import ItemState
from app.models.brief_payload_models import UnreadSource
from app.models.brief_pool_models import (
    DataSeries,
    GoalState,
    QuoteSpan,
    RunsPerDay,
    SeriesPoint,
    SeriesShape,
    ThreadActivity,
)
from app.models.calendar_models import GoogleCalendarEventDateTime, GoogleCalendarEventResource
from app.models.scout_models import (
    PeopleRole,
    Signal,
    SignalImportance,
    SignalMemoryDocument,
)
from app.models.todo_models import ExternalRefSource
from app.services.briefing.artifacts import ArtifactFact
from app.services.briefing.calendar_read import CalendarGap
from app.services.briefing.clock import DayWindow
from app.services.briefing.composition.coverage import unsaid_facts
from app.services.briefing.fact_pool import render
from app.services.briefing.fact_pool.pool import FactPool, PoolContext, PoolReads, build_fact_pool
from app.services.briefing.fact_pool.render import (
    Voiced,
    context_block,
    goal_line,
    group_lines,
    item_line,
    item_lines,
    item_state,
    pool_block,
    repeat_note,
    series_line,
)
from app.services.briefing.goals import StatedGoal
from app.services.briefing.slots import BriefFact
from app.services.briefing.work import read_work

USER_ID = make_user_id()
KOLKATA = ZoneInfo("Asia/Kolkata")
WINDOW = DayWindow(first_day=date(2026, 11, 5), days=7, tz=KOLKATA)
NOW = datetime(2026, 11, 11, 2, 30, tzinfo=UTC)
CONTEXT = PoolContext(
    reader="Ada",
    clock=user_clock("Asia/Kolkata", date(2026, 11, 11)),
    calendar=2,
    calendar_span="today",
    done_since=datetime(2026, 11, 10, tzinfo=UTC),
    recent_openings=[],
)


def _at(day: int, hour: int) -> datetime:
    return datetime(2026, 11, day, hour, tzinfo=KOLKATA).astimezone(UTC)


_MAYA = Signal(
    integration_id="gmail",
    app="Gmail",
    external_id="m-1",
    kind="email waiting on your reply",
    title="Re: Series A term sheet",
    people=["Maya Chen"],
    text="Can you confirm the preference by Friday? Our partners meet Monday.",
    author="Maya Chen",
)
_INVOICE = Signal(
    integration_id="stripe",
    app="Stripe",
    external_id="in_1",
    kind="open invoice",
    title="INV-2207 Acme Corp",
    amount=4800,
    amount_unit="USD",
)


class Stores:
    """What each store holds for the user: a realistic week."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.completed = AsyncMock(
            return_value=[
                make_todo(
                    "GAIA privacy labels",
                    GAIA_TRACKED_LABEL,
                    completed=True,
                    completed_at=_at(10, 9),
                    completed_by=TodoCompleter.GAIA,
                ),
                make_todo("Call the bank", completed=True, completed_at=_at(11, 7)),
            ]
        )
        self.threads = AsyncMock(
            return_value=ThreadActivity(taken=[0, 0, 0, 0, 0, 1, 0], closed=[0] * 7)
        )
        self.verdicts = AsyncMock(return_value={DeskBucket.JUNK: 3})
        self.rhythm = AsyncMock(return_value=[SimpleNamespace(id="wf-daily-brief")])
        self.runs = AsyncMock(
            return_value=RunsPerDay(succeeded=[0] * 7, failed=[0, 0, 0, 0, 1, 0, 0])
        )
        self.open_todos = AsyncMock(return_value=[make_todo("GAIA beta invite email")])
        self.tracked = AsyncMock(return_value=[])
        for owner, name, mock in (
            (todo_repository, "list_completed_since", self.completed),
            (todo_repository, "count_external_ref_activity_by_day", self.threads),
            (todo_repository, "list_open_user_todos", self.open_todos),
            (todo_repository, "list_active_tracked", self.tracked),
            (email_verdict_repository, "count_by_bucket_since", self.verdicts),
            (workflow_repository, "find_system_workflows", self.rhythm),
            (workflow_executions_repository, "count_runs_by_day", self.runs),
        ):
            monkeypatch.setattr(owner, name, mock)


@pytest.fixture
def stores(monkeypatch: pytest.MonkeyPatch) -> Stores:
    return Stores(monkeypatch)


async def _reads() -> PoolReads:
    items = {
        1: BriefCandidate(
            origin=CandidateOrigin.APP_SIGNAL,
            source="gmail",
            app="Gmail",
            state=ItemState.YOU,
            title=_MAYA.title,
            people=["Maya Chen"],
            signal=_MAYA,
        ),
        2: BriefCandidate(
            origin=CandidateOrigin.TRACKED,
            source="stripe",
            app="Stripe",
            state=ItemState.YOU,
            title=_INVOICE.title,
        ),
        3: BriefCandidate(
            origin=CandidateOrigin.EVENT,
            source="googlecalendar",
            app="Google Calendar",
            state=ItemState.NOTE,
            title="Board call",
        ),
    }
    meeting = GoogleCalendarEventResource(
        summary="Board call",
        start=GoogleCalendarEventDateTime(dateTime="2026-11-11T15:00:00+05:30"),
        end=GoogleCalendarEventDateTime(dateTime="2026-11-11T16:30:00+05:30"),
    )
    return PoolReads(
        items=items,
        signals=[_MAYA, _INVOICE],
        calendar=[meeting],
        goals=[StatedGoal("Launch the GAIA mobile app", ("GAIA",))],
        criteria={"Gmail": "a person waiting on a reply"},
        work=await read_work(USER_ID, WINDOW.start),
    )


async def _pool() -> FactPool:
    return await build_fact_pool(USER_ID, WINDOW, await _reads(), CONTEXT, NOW)


class TestTheFactPool:
    async def test_every_source_adds_its_series_quotes_and_goals_beside_the_items(
        self, stores: Stores
    ) -> None:
        pool = await _pool()

        assert [s.id for s in pool.series] == [
            "gaia_finished",
            "you_finished",
            "calendar_meeting_hours",
            "gmail_threads_taken",
            "gmail_sorted",
            "workflows_failed",
            "stripe_open_invoice_usd",
        ]
        assert [(q.id, q.author, q.item_id) for q in pool.quotes] == [("q1", "Maya Chen", 1)]
        [goal] = pool.goals
        assert (goal.done, goal.open, goal.linked) == (
            1,
            1,
            ["GAIA privacy labels", "GAIA beta invite email"],
        )
        assert pool.composable

    async def test_each_store_is_read_for_this_user_over_the_window(self, stores: Stores) -> None:
        await _pool()

        stores.completed.assert_awaited_once_with(USER_ID, since=WINDOW.start)
        stores.threads.assert_awaited_once_with(
            USER_ID, ExternalRefSource.GMAIL_THREAD, day_starts=WINDOW.day_starts
        )
        stores.verdicts.assert_awaited_once_with(
            USER_ID, since=datetime(2026, 11, 10, 2, 30, tzinfo=UTC)
        )
        stores.runs.assert_awaited_once_with(
            USER_ID, WINDOW.day_starts, exclude_workflow_ids=["wf-daily-brief"]
        )
        stores.rhythm.assert_awaited_once_with(USER_ID, BRIEFING_RHYTHM_WORKFLOW_KEYS)
        stores.open_todos.assert_awaited_once_with(USER_ID, limit=0)
        stores.tracked.assert_awaited_once_with(USER_ID, limit=0)

    async def test_a_goals_open_work_untouched_a_week_by_now_is_stuck(self, stores: Stores) -> None:
        stores.open_todos.return_value = [
            make_todo("GAIA beta invite email", activity_at=_at(10, 9)),
            make_todo("GAIA store listing", activity_at=_at(3, 9)),
        ]

        [goal] = (await _pool()).goals

        assert goal.stalled == ["GAIA store listing"]

    async def test_each_apps_criteria_ride_with_the_pool(self, stores: Stores) -> None:
        pool = await _pool()

        assert pool.criteria == {"Gmail": "a person waiting on a reply"}

    async def test_a_failure_and_a_deadline_today_reach_the_composer_marked_must_show(
        self, stores: Stores
    ) -> None:
        reads = await _reads()
        failed = BriefCandidate(
            origin=CandidateOrigin.FAILED_RUN,
            source="gaia",
            app="GAIA",
            state=ItemState.FAILED,
            title="Nightly sync failed",
        )
        due = BriefCandidate(
            origin=CandidateOrigin.OWN_TODO,
            source="gaia",
            app="GAIA",
            state=ItemState.YOU,
            title="File the return",
            due_at=datetime(2026, 11, 11, 9, tzinfo=UTC),
        )
        with_failure = PoolReads(
            items={**reads.items, 4: failed, 5: due},
            signals=[],
            calendar=[],
            goals=[],
            criteria={},
            work=reads.work,
        )

        pool = await build_fact_pool(USER_ID, WINDOW, with_failure, CONTEXT, NOW)

        assert [i for i, c in pool.items.items() if c.must_show] == [4, 5]

    async def test_a_pool_of_only_the_calendar_has_nothing_to_compose(
        self, stores: Stores, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stores.completed.return_value = []
        stores.threads.return_value = ThreadActivity(taken=[0] * 7, closed=[0] * 7)
        stores.verdicts.return_value = {}
        stores.runs.return_value = RunsPerDay(succeeded=[0] * 7, failed=[0] * 7)
        reads = await _reads()
        only_event = PoolReads(
            items={3: reads.items[3]},
            signals=[],
            calendar=[],
            goals=[],
            criteria={},
            work=reads.work,
        )

        pool = await build_fact_pool(USER_ID, WINDOW, only_event, CONTEXT, NOW)

        assert not pool.composable


class TestThePoolAsTheComposerReadsIt:
    async def test_every_item_series_quote_and_goal_is_laid_out_by_id(self, stores: Stores) -> None:
        block = pool_block(await _pool())

        # Every reader of the pool, the composer and its checkers, reads the states alike.
        # Done means done in this brief's own window, never "overnight" whatever the window.
        assert block.startswith(
            "ITEMS (done by GAIA / done by the user / closed: finished since Tue Nov 10, 5:30 AM,"
        )
        assert "overnight" not in block

        assert (
            "1. [Gmail] found by its scout: Re: Series A term sheet | names Maya Chen"
            " (the app does not say their part in it) | GAIA can only read Gmail: no offer on it"
        ) in block
        assert "3. [Google Calendar] calendar event: Board call" in block
        assert (
            "calendar_meeting_hours | Meeting hours, in hours (Google Calendar), time_series of 7 "
            "points | per day: Thu Nov 5 0 · Fri Nov 6 0 · Sat Nov 7 0 · Sun Nov 8 0 · Mon Nov 9 0 "
            "· Tue Nov 10 0 · Wed Nov 11 (today) 1.5 | figures: total 1.5, peak 1.5, "
            "peak_at Wednesday, low 0, latest 1.5"
        ) in block
        assert (
            "gmail_sorted | Mail sorted since yesterday, in emails (Gmail), categorical of 1 "
            "points | by category: Junk 3 | figures: total 3, peak 3, peak_at Junk, low 3"
        ) in block
        assert 'q1 | Maya Chen, in Gmail, on item 1: "Can you confirm the preference' in block
        assert (
            'g1 | "Launch the GAIA mobile app" | linked todos: 1 finished since '
            "Thu Nov 5 (1 by GAIA), 1 open: GAIA privacy labels; GAIA beta invite email"
        ) in block


class TestSeveralOfEachPart:
    async def test_series_quotes_and_goals_each_take_a_line(self, stores: Stores) -> None:
        pool = await _pool()
        crowded = replace(
            pool,
            quotes=[pool.quotes[0], pool.quotes[0].model_copy(update={"id": "q2"})],
            goals=[pool.goals[0], pool.goals[0].model_copy(update={"id": "g2"})],
        )

        lines = pool_block(crowded).splitlines()

        assert [
            line.split(" | ")[0]
            for line in lines[lines.index("SERIES") + 1 : lines.index("QUOTES")]
        ] == [s.id for s in pool.series]
        assert [
            line.split(" | ")[0] for line in lines[lines.index("QUOTES") + 1 : lines.index("GOALS")]
        ] == ["q1", "q2"]
        assert [line.split(" | ")[0] for line in lines[lines.index("GOALS") + 1 :]] == ["g1", "g2"]


class TestTheContextBlock:
    def test_the_day_the_calendar_and_how_recent_briefs_opened_are_each_a_line(self) -> None:
        context = replace(
            CONTEXT,
            clock=user_clock("Asia/Kolkata", date(2026, 11, 5)),
            recent_openings=["Priya replied overnight.", "Big day for the raise."],
        )

        assert context_block(context).splitlines() == [
            "Thu Nov 5, 2026, Asia/Kolkata.",
            "Calendar today: 2 event(s), every one listed below.",
            'Recent briefs opened on: "Priya replied overnight."; "Big day for the raise.". '
            "Lead somewhere new unless the same thing still matters most.",
        ]

    def test_an_empty_calendar_and_no_openings_say_just_that(self) -> None:
        assert context_block(replace(CONTEXT, calendar=0)).splitlines() == [
            "Wed Nov 11, 2026, Asia/Kolkata.",
            "Nothing on the calendar today.",
        ]

    def test_with_no_calendar_connected_it_never_says_the_calendar_is_empty(self) -> None:
        unconnected = replace(CONTEXT, calendar=CalendarGap.NOT_CONNECTED)

        assert context_block(unconnected).splitlines() == [
            "Wed Nov 11, 2026, Asia/Kolkata.",
            NO_CALENDAR_CONNECTED,
        ]

    def test_a_calendar_that_did_not_answer_is_never_called_empty(self) -> None:
        unread = replace(CONTEXT, calendar=CalendarGap.UNAVAILABLE)

        assert context_block(unread).splitlines() == [
            "Wed Nov 11, 2026, Asia/Kolkata.",
            CALENDAR_UNAVAILABLE,
        ]

    def test_each_app_that_went_unread_is_named_once(self) -> None:
        unread = replace(
            CONTEXT,
            unread=[
                UnreadSource(app="Slack", reason=ReadReason.READ_FAILED),
                UnreadSource(app="Notion", reason=ReadReason.READ_FAILED),
                UnreadSource(app="Slack", reason=ReadReason.READ_FAILED),
            ],
        )

        assert context_block(unread).splitlines() == [
            "Wed Nov 11, 2026, Asia/Kolkata.",
            "Calendar today: 2 event(s), every one listed below.",
            "Not read this time: Slack, Notion. Nothing is known about what they hold today:"
            " never say they hold nothing, or that nothing there needs the user. Name every one"
            " of them in the message, in one short plain line near the end.",
        ]

    def test_an_app_whose_sign_in_died_is_named_for_a_reconnect(self) -> None:
        unread = replace(
            CONTEXT,
            unread=[
                UnreadSource(app="GitHub", reason=ReadReason.SIGNED_OUT),
                UnreadSource(app="Slack", reason=ReadReason.READ_FAILED),
                UnreadSource(app="GitHub", reason=ReadReason.SIGNED_OUT),
                UnreadSource(app="Linear", reason=ReadReason.SIGNED_OUT),
            ],
        )

        assert context_block(unread).splitlines()[2] == (
            "Not read this time: GitHub, Slack, Linear. Nothing is known about what they hold"
            " today: never say they hold nothing, or that nothing there needs the user. Name"
            " every one of them in the message, in one short plain line near the end. Signed"
            " out: GitHub, Linear. Their sign-in expired, so they stay unread until the user"
            " reconnects them in Settings, Integrations: say so in that line."
        )


class TestTheVoicesLine:
    """The voice reads the composition's line, with the slots that write its time and count."""

    @staticmethod
    def _item(**fields: object) -> BriefCandidate:
        return BriefCandidate(
            origin=CandidateOrigin.TRACKED,
            source="gaia",
            app="GAIA",
            state=ItemState.YOU,
            title="Reply to Maya",
            gaia_acts=True,
        ).model_copy(update=fields)

    def test_a_timed_item_says_its_time_and_count_by_their_slots_and_the_brief_title(
        self,
    ) -> None:
        item = self._item(time="3:00 PM", count=3, url="https://mail.google.com/t/1")
        fact = BriefFact(title="Maya's term sheet", time="3:00 PM", count=3)

        assert item_line(7, item, CONTEXT.clock, Voiced(fact, linkable=True)) == (
            "7. [GAIA] waiting on you: Maya's term sheet | at [[fact:7.time]] (3:00 PM)"
            " | [[fact:7.count]] (3) todos on this one subject | linkable"
        )

    def test_a_must_show_item_says_why_to_the_composition_and_the_voice_does_not_hear_it(
        self,
    ) -> None:
        failed = self._item(state=ItemState.FAILED, must_show=MustShowReason.FAILED)
        due = self._item(must_show=MustShowReason.DUE_TODAY)

        assert item_line(1, failed, CONTEXT.clock).endswith(" | must show: failed")
        assert item_line(1, due, CONTEXT.clock).endswith(" | must show: due today")
        assert "must show" not in item_line(1, self._item(), CONTEXT.clock)
        assert "must show" not in item_line(1, due, CONTEXT.clock, Voiced(BriefFact(title="Reply")))

    def test_a_due_item_says_its_due_day_by_its_slot(self) -> None:
        item = self._item(due_at=datetime(2026, 11, 11, 19, 30, tzinfo=UTC))

        line = item_line(2, item, CONTEXT.clock, Voiced(BriefFact(title="Rent", time="Thu Nov 12")))

        assert line.endswith("| due [[fact:2.time]] (Thu Nov 12)")

    def test_with_no_time_to_write_no_time_is_said(self) -> None:
        item = self._item(due_at=datetime(2026, 11, 11, 19, 30, tzinfo=UTC))

        line = item_line(2, item, CONTEXT.clock, Voiced(BriefFact(title="Rent")))

        assert line == "2. [GAIA] waiting on you: Rent"

    @pytest.mark.regression
    def test_a_scout_row_reads_as_the_composition_placed_it_to_the_voice(self) -> None:
        """Regression: every scout row reached the composition as "waiting on you", whatever its stage."""
        item = self._item(app="Gmail", signal=_MAYA, origin=CandidateOrigin.APP_SIGNAL)

        told = item_line(1, item, CONTEXT.clock)
        voiced = item_line(
            1, item, CONTEXT.clock, Voiced(BriefFact(title="Maya", kind=ItemState.NOTE))
        )

        assert told.startswith("1. [Gmail] found by its scout: ")
        assert voiced.startswith("1. [Gmail] note: Maya")

    @pytest.mark.parametrize("acts", [True, False], ids=["acts", "reads-only"])
    def test_whether_gaia_can_act_is_told_to_the_composition_never_the_voice(
        self, acts: bool
    ) -> None:
        """Replay of Nov 8: told "GAIA can act on it", the voice ended the brief on an offer."""
        item = self._item(app="Gmail", gaia_acts=acts)

        voiced = item_line(1, item, CONTEXT.clock, Voiced(BriefFact(title="Reply to Maya")))

        assert voiced == "1. [Gmail] waiting on you: Reply to Maya"
        assert item_line(1, item, CONTEXT.clock).endswith(
            "| GAIA can act on it" if acts else "| GAIA can only read Gmail: no offer on it"
        )

    def test_the_day_gaia_is_back_on_its_work_is_written_by_the_time_slot_when_untimed(
        self,
    ) -> None:
        item = self._item(
            state=ItemState.GAIA,
            standing="paused: waiting on your notes",
            back_at=datetime(2026, 11, 12, 9, 0, tzinfo=UTC),
        )
        voiced = Voiced(BriefFact(title="Draft the deck"))

        assert item_line(5, item, CONTEXT.clock, voiced) == (
            "5. [GAIA] open: Draft the deck"
            " | stands: paused: waiting on your notes [[fact:5.time]] (Thu Nov 12)"
        )
        assert item_line(5, item, CONTEXT.clock).split(" | ")[1] == (
            "stands: paused: waiting on your notes Thu Nov 12"
        )

    @pytest.mark.parametrize(
        "timing",
        [{"time": "3:00 PM"}, {"due_at": datetime(2026, 11, 13, 9, 0, tzinfo=UTC)}],
        ids=["timed", "due"],
    )
    def test_a_timed_or_due_item_keeps_the_time_slot_for_its_own_time(
        self, timing: dict[str, object]
    ) -> None:
        item = self._item(
            state=ItemState.GAIA,
            standing="paused: waiting on your notes",
            back_at=datetime(2026, 11, 12, 9, 0, tzinfo=UTC),
            **timing,
        )

        line = item_line(5, item, CONTEXT.clock, Voiced(BriefFact(title="Draft the deck")))

        assert line.split(" | ")[1] == "stands: paused: waiting on your notes Thu Nov 12"

    def test_only_what_the_brief_can_link_is_linkable_to_the_voice(self) -> None:
        item = self._item(url="https://mail.google.com/t/1", todo_id="t1")

        line = item_line(1, item, CONTEXT.clock, Voiced(BriefFact(title="Reply to Maya")))

        assert "linkable" not in line
        assert "| linkable |" in item_line(1, item, CONTEXT.clock)

    def test_gaias_work_says_its_result_size_and_that_it_waits_on_the_user(self) -> None:
        art = ArtifactFact(snippet="Twelve investors vetted", chars=900, action=True)

        line = item_line(
            1, self._item(), CONTEXT.clock, Voiced(BriefFact(title="Investors"), True, art)
        )

        assert line.endswith(
            "| linkable | summary: Twelve investors vetted"
            " | artifact holds ~900 chars | waiting on you"
        )

    def test_work_with_no_result_yet_says_only_its_size(self) -> None:
        art = ArtifactFact(snippet="", chars=0, action=False)

        line = item_line(
            1, self._item(), CONTEXT.clock, Voiced(BriefFact(title="Venue"), False, art)
        )

        assert line == "1. [GAIA] waiting on you: Venue | artifact holds ~0 chars"


class TestAnItemLine:
    def test_a_due_date_is_the_users_own_day_not_utcs(self) -> None:
        """Regression: a todo due 1 AM in Kolkata read as due the day before, its UTC date."""
        item = BriefCandidate(
            origin=CandidateOrigin.TRACKED,
            source="gaia",
            app="GAIA",
            state=ItemState.YOU,
            title="Rent",
            due_at=datetime(2026, 11, 11, 19, 30, tzinfo=UTC),
            gaia_acts=True,
        )

        assert (
            item_line(1, item, CONTEXT.clock)
            == "1. [GAIA] waiting on you: Rent | due Thu Nov 12 | GAIA can act on it"
        )

    def test_an_undated_own_todo_reads_as_on_their_list_not_waiting(self) -> None:
        item = BriefCandidate(
            origin=CandidateOrigin.BACKLOG,
            source="gaia",
            app="GAIA",
            state=ItemState.YOU,
            title="Plan Q1",
            gaia_acts=True,
        )

        assert item_line(4, item, CONTEXT.clock) == (
            "4. [GAIA] on their list, undated: Plan Q1 | GAIA can act on it"
        )

    def test_an_item_an_earlier_brief_showed_as_it_stands_is_marked_still_open(self) -> None:
        shown = SignalMemoryDocument(
            user_id=USER_ID,
            integration_id=None,
            external_id="todo:t1",
            first_seen=datetime(2026, 11, 8, 3, tzinfo=UTC),
            times_shown=2,
            last_shown=datetime(2026, 11, 10, 3, tzinfo=UTC),
            last_state="you",
        )
        item = BriefCandidate(
            origin=CandidateOrigin.TRACKED,
            source="gaia",
            app="GAIA",
            state=ItemState.YOU,
            title="Approve the MSA",
            memory=shown,
            gaia_acts=True,
        )

        assert item_line(2, item, CONTEXT.clock) == (
            "2. [GAIA] waiting on you: Approve the MSA | GAIA can act on it | already shown,"
            " still open (first seen 3 days ago, mentioned 2 time(s), last yesterday)"
        )
        was_running = shown.model_copy(update={"last_state": "gaia"})
        moved = item.model_copy(update={"moved": True, "memory": was_running})
        assert item_line(2, moved, CONTEXT.clock) == (
            "2. [GAIA] waiting on you: Approve the MSA | GAIA can act on it"
            " | moved since the last brief: was in progress"
        )

    def test_an_item_says_every_fact_its_producer_knows_in_order(self) -> None:
        item = BriefCandidate(
            origin=CandidateOrigin.TRACKED,
            source="github",
            app="GitHub",
            state=ItemState.FAILED,
            title="Deploy broke",
            detail="CI red on main",
            time="4:00 PM",
            due_at=datetime(2026, 11, 12, 9, tzinfo=UTC),
            people=["Maya Chen", "Ravi Rao"],
            count=3,
            action=BriefAction.RETRY,
            outcome=BriefOutcome.DRAFTED,
            url="https://example.com/pr/1",
            importance=SignalImportance.HIGH,
            also_in=["Slack", "Linear"],
        )

        assert item_line(7, item, CONTEXT.clock) == (
            "7. [GitHub] failed, important: Deploy broke | CI red on main | at 4:00 PM"
            " | due Thu Nov 12 | names Maya Chen, Ravi Rao (the app does not say their part in it)"
            " | 3 todos on this one subject | action retry | outcome drafted | linkable"
            " | GAIA can only read GitHub: no offer on it | also found by Slack, Linear"
        )

    def test_an_app_item_marks_the_person_who_is_the_user(self) -> None:
        signal = Signal(
            integration_id="github",
            app="GitHub",
            external_id="7",
            kind="pull request",
            title="PR 7",
            people=["Aryan", "Sam"],
            people_you=["Aryan"],
        )
        item = BriefCandidate(
            origin=CandidateOrigin.APP_SIGNAL,
            source="github",
            app="GitHub",
            state=ItemState.YOU,
            title="PR 7",
            people=["Aryan", "Sam"],
            signal=signal,
        )

        assert item_line(3, item, CONTEXT.clock).split(" | ")[1] == (
            "names Aryan (this is the user: say you, never their name), Sam"
            " (the app does not say their part in it)"
        )

    @pytest.mark.parametrize(
        ("finished_by", "state"),
        [
            (TodoCompleter.GAIA, "done by GAIA"),
            (TodoCompleter.USER, "done by the user"),
            (None, "done, who finished it is not recorded"),
        ],
    )
    def test_a_done_todo_says_who_finished_it(
        self, finished_by: TodoCompleter | None, state: str
    ) -> None:
        item = BriefCandidate(
            origin=CandidateOrigin.TRACKED,
            source="gaia",
            app="GAIA",
            state=ItemState.LOOKBACK,
            title="Investor update",
            todo_id="t1",
            finished_by=finished_by,
            gaia_acts=True,
        )

        assert item_line(1, item, CONTEXT.clock) == (
            f"1. [GAIA] {state}: Investor update | linkable | GAIA can act on it"
        )

    def test_a_done_item_that_is_no_todo_reads_as_done(self) -> None:
        item = BriefCandidate(
            origin=CandidateOrigin.TRACKED,
            source="github",
            app="GitHub",
            state=ItemState.LOOKBACK,
            title="PR merged",
        )

        assert item_line(1, item, CONTEXT.clock) == (
            "1. [GitHub] done: PR merged | GAIA can only read GitHub: no offer on it"
        )

    def test_gaias_work_not_being_worked_on_reads_open_and_says_where_it_stands(self) -> None:
        item = BriefCandidate(
            origin=CandidateOrigin.TRACKED,
            source="gaia",
            app="GAIA",
            state=ItemState.GAIA,
            title="Draft the deck",
            standing="paused: waiting on your notes",
            todo_id="t2",
            gaia_acts=True,
        )

        assert item_line(5, item, CONTEXT.clock) == (
            "5. [GAIA] open: Draft the deck | stands: paused: waiting on your notes"
            " | linkable | GAIA can act on it"
        )

    def test_the_people_take_the_part_their_app_names_only_when_they_are_its_people(
        self,
    ) -> None:
        review = Signal(
            integration_id="github",
            app="GitHub",
            external_id="pr-1",
            kind="pull request awaiting your review",
            title="Fix login",
            people=["Ravi Rao"],
            people_role=PeopleRole.REVIEWER,
        )
        item = BriefCandidate(
            origin=CandidateOrigin.APP_SIGNAL,
            source="github",
            app="GitHub",
            state=ItemState.YOU,
            title="Fix login",
            people=["Ravi Rao"],
            signal=review,
        )
        folded = item.model_copy(update={"people": ["Ravi Rao", "Maya Chen"]})

        assert item_line(1, item, CONTEXT.clock) == (
            "1. [GitHub] found by its scout: Fix login | reviewer: Ravi Rao"
            " | GAIA can only read GitHub: no offer on it"
        )
        assert item_line(1, folded, CONTEXT.clock) == (
            "1. [GitHub] found by its scout: Fix login | names Ravi Rao, Maya Chen"
            " (the app does not say their part in it) | GAIA can only read GitHub: no offer on it"
        )

    def test_a_plain_item_is_only_its_head(self) -> None:
        item = BriefCandidate(
            origin=CandidateOrigin.TRACKED,
            source="stripe",
            app="Stripe",
            state=ItemState.NOTE,
            title="Payout sent",
        )

        assert (
            item_line(2, item, CONTEXT.clock)
            == "2. [Stripe] note: Payout sent | GAIA can only read Stripe: no offer on it"
        )

    def test_one_request_is_not_called_a_group(self) -> None:
        item = BriefCandidate(
            origin=CandidateOrigin.TRACKED,
            source="stripe",
            app="Stripe",
            state=ItemState.NOTE,
            title="Payout",
            count=1,
        )
        grouped = item.model_copy(update={"count": 2})

        assert item_line(1, item, CONTEXT.clock) == (
            "1. [Stripe] note: Payout | GAIA can only read Stripe: no offer on it"
        )
        assert "| 2 todos on this one subject |" in item_line(1, grouped, CONTEXT.clock)

    @pytest.mark.parametrize(("url", "todo_id"), [("https://x.test", None), (None, "t1")])
    def test_an_item_with_either_a_url_or_a_todo_is_linkable(
        self, url: str | None, todo_id: str | None
    ) -> None:
        item = BriefCandidate(
            origin=CandidateOrigin.TRACKED,
            source="gmail",
            app="Gmail",
            state=ItemState.YOU,
            title="Reply",
            url=url,
            todo_id=todo_id,
        )

        assert item_line(1, item, CONTEXT.clock) == (
            "1. [Gmail] waiting on you: Reply | linkable | GAIA can only read Gmail: no offer on it"
        )

    def test_a_calendar_event_is_not_named_by_its_state(self) -> None:
        item = BriefCandidate(
            origin=CandidateOrigin.EVENT,
            source="googlecalendar",
            app="Google Calendar",
            state=ItemState.NOTE,
            title="Board call",
        )

        assert (
            item_line(3, item, CONTEXT.clock)
            == "3. [Google Calendar] calendar event: Board call | GAIA can only read Google Calendar: no offer on it"
        )


class TestAnEmptyPool:
    def test_the_pool_says_each_due_date_on_the_users_own_day(self) -> None:
        rent = BriefCandidate(
            origin=CandidateOrigin.TRACKED,
            source="gaia",
            app="GAIA",
            state=ItemState.YOU,
            title="Rent",
            due_at=datetime(2026, 11, 11, 19, 30, tzinfo=UTC),
            gaia_acts=True,
        )
        pool = FactPool(
            items={1: rent}, series=[], quotes=[], goals=[], context=CONTEXT, criteria={}
        )

        assert (
            pool_block(pool).split("\n")[1]
            == "1. [GAIA] waiting on you: Rent | due Thu Nov 12 | GAIA can act on it"
        )

    def test_each_app_is_one_group_listing_its_items_and_how_many_are_news(self) -> None:
        def item(source: str, app: str, **fields: object) -> BriefCandidate:
            return BriefCandidate.model_validate(
                {"origin": "app_signal", "source": source, "app": app, "state": "you", "title": "T"}
                | fields
            )

        items = {
            1: item("gmail", "Gmail"),
            2: item("linear", "Linear", seen_before=True),
            3: item("gmail", "Gmail", seen_before=True),
            4: item("googlecalendar", "Google Calendar", origin="event"),
            5: item("linear", "Linear"),
            6: item("linear", "Linear", moved=True),
            7: item("slack", "Slack", seen_before=True),
            8: item("linear", "Linear", state="lookback", gone=True),
        }
        pool = FactPool(items=items, series=[], quotes=[], goals=[], context=CONTEXT, criteria={})

        assert group_lines(pool) == [
            "G1 | Gmail | items 1, 3 | 1 with news: 1 new since the last brief, 0 moved, 0 gone",
            "G2 | Linear | items 2, 5, 6, 8 | 3 with news: 1 new since the last brief, 1 moved, 1 gone",
            "G3 | Slack | items 7 | 0 with news",
        ]
        assert "GROUPS\n" + "\n".join(group_lines(pool)) + "\nSERIES" in pool_block(pool)

    def test_an_item_of_gaias_own_that_moved_says_where_it_stood_and_a_scout_row_does_not(
        self,
    ) -> None:
        """Founder ask (Dec 15): each mention says what changed since yesterday."""
        memory = SignalMemoryDocument(
            user_id="u", integration_id=None, external_id="todo:1", last_state="gaia"
        )
        mine = TestTheVoicesLine._item
        moved = mine(memory=memory, moved=True)
        still = mine(memory=memory)
        row = mine(memory=memory, moved=True, origin=CandidateOrigin.APP_SIGNAL, signal=_MAYA)

        assert item_line(1, moved, CONTEXT.clock).endswith(
            " | moved since the last brief: was in progress"
        )
        assert "moved since" not in item_line(1, still, CONTEXT.clock)
        unknown = mine(memory=memory.model_copy(update={"last_state": None}), moved=True)
        assert "moved since" not in item_line(1, unknown, CONTEXT.clock)
        assert "moved since the last brief" not in item_line(1, row, CONTEXT.clock)

    def test_an_event_or_must_show_item_is_listed_and_the_items_after_it_still_are(self) -> None:
        def item(n: int, **fields: object) -> BriefCandidate:
            return BriefCandidate.model_validate(
                {
                    "origin": "app_signal",
                    "source": "linear",
                    "app": "Linear",
                    "state": "you",
                    "title": f"ENG-{n}",
                }
                | fields
            )

        items = {
            1: item(1, origin="event", source="googlecalendar", app="Google Calendar"),
            2: item(2, must_show=MustShowReason.REAL_PROBLEM),
            3: item(3),
        }
        pool = FactPool(items=items, series=[], quotes=[], goals=[], context=CONTEXT, criteria={})

        assert item_lines(pool) == [item_line(n, items[n], CONTEXT.clock) for n in (1, 2, 3)]

    @pytest.mark.parametrize("over", [0, 1], ids=["fits-exactly", "one-char-over"])
    def test_a_line_that_fits_its_groups_share_exactly_is_listed_whole_and_one_over_is_not(
        self, monkeypatch: pytest.MonkeyPatch, over: int
    ) -> None:
        def row(n: int) -> BriefCandidate:
            return BriefCandidate.model_validate(
                {
                    "origin": "app_signal",
                    "source": "linear",
                    "app": "Linear",
                    "state": "you",
                    "title": f"ENG-{n}",
                }
            )

        items = {n: row(n) for n in range(1, 4)}
        pool = FactPool(items=items, series=[], quotes=[], goals=[], context=CONTEXT, criteria={})
        whole = [item_line(n, items[n], CONTEXT.clock) for n in (1, 2, 3)]
        short = [f"{n}. [Linear] waiting on you: ENG-{n}" for n in (1, 2, 3)]
        monkeypatch.setattr(render, "BRIEF_GROUP_LINES_CHARS", len(whole[0]) + len(whole[1]) - over)
        monkeypatch.setattr(
            render, "BRIEF_GROUP_TITLES_CHARS", len(short[2]) + (len(short[1]) - 1) * over
        )

        lines = item_lines(pool)

        if over:
            assert lines == [
                whole[0],
                short[1],
                "and 1 more items of G1, not listed: sum them up in the group's note",
            ]
        else:
            assert lines == [whole[0], whole[1], short[2]]

    def test_a_flooded_group_is_listed_in_a_bounded_share_and_its_must_show_items_whole(
        self,
    ) -> None:
        """No count cap: 500 rows of one app reach the composer within its share, none dropped."""

        def row(n: int, **fields: object) -> BriefCandidate:
            return BriefCandidate.model_validate(
                {
                    "origin": "app_signal",
                    "source": "linear",
                    "app": "Linear",
                    "state": "you",
                    "title": f"ENG-{n} retries",
                    "detail": "x" * 150,
                }
                | fields
            )

        items = {n: row(n) for n in range(1, 501)}
        items[500] = row(500, must_show=MustShowReason.REAL_PROBLEM)
        pool = FactPool(items=items, series=[], quotes=[], goals=[], context=CONTEXT, criteria={})

        lines = item_lines(pool)

        whole = [line for line in lines if "x" * 150 in line]
        titles = [line for line in lines if line.endswith(" retries")]
        assert sum(map(len, lines)) < BRIEF_GROUP_LINES_CHARS + BRIEF_GROUP_TITLES_CHARS + 1000
        assert whole[-1].startswith("500. [Linear]")
        assert titles[0] == f"{len(whole)}. [Linear] waiting on you: ENG-{len(whole)} retries"
        unlisted = 499 - (len(whole) - 1) - len(titles)
        assert lines[-1] == (
            f"and {unlisted} more items of G1, not listed: sum them up in the group's note"
        )

    def test_a_row_past_its_groups_whole_share_keeps_its_state_and_repeat_note(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """#2284 review: title-only rows lost "found by its scout" and the repeat note."""
        memory = SignalMemoryDocument(
            user_id="u", integration_id="linear", external_id="ENG-2", times_shown=1
        )
        items = {1: _flood_row(1), 2: _flood_row(2, memory=memory, signal=_SIGNAL)}
        pool = FactPool(items=items, series=[], quotes=[], goals=[], context=CONTEXT, criteria={})
        monkeypatch.setattr(
            render, "BRIEF_GROUP_LINES_CHARS", len(item_line(1, items[1], CONTEXT.clock))
        )

        short = item_lines(pool)[1]

        assert short.startswith(f"2. [Linear] {item_state(items[2])}: ENG-2 retries")
        assert repeat_note(items[2], CONTEXT.clock) in short
        assert "x" * 150 not in short

    def test_a_changed_row_past_its_groups_whole_share_still_says_how_it_changed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """#2317 review: a title-only row lost "due moved from Fri to Mon", so the change went unsaid."""
        items = {
            1: _flood_row(1),
            2: _flood_row(2, changes=["due moved from Fri Oct 23 to Mon Oct 26"]),
        }
        pool = FactPool(items=items, series=[], quotes=[], goals=[], context=CONTEXT, criteria={})
        monkeypatch.setattr(
            render, "BRIEF_GROUP_LINES_CHARS", len(item_line(1, items[1], CONTEXT.clock))
        )

        short = item_lines(pool)[1]

        assert "x" * 150 not in short
        assert short.endswith(" | due moved from Fri Oct 23 to Mon Oct 26")

    def test_a_flooded_groups_line_names_only_the_items_listed_and_counts_the_rest(self) -> None:
        """#2284 review: the GROUPS line listed all 500 ids after the items were cut to a share."""
        items = {n: _flood_row(n) for n in range(1, 501)}
        pool = FactPool(items=items, series=[], quotes=[], goals=[], context=CONTEXT, criteria={})

        listed = [int(line.split(".")[0]) for line in item_lines(pool) if line[0].isdigit()]
        [group] = group_lines(pool)

        assert f"items {', '.join(map(str, listed))} and {500 - len(listed)} more |" in group
        assert len(pool_block(pool)) < BRIEF_GROUP_LINES_CHARS + BRIEF_GROUP_TITLES_CHARS + 1500

    def test_a_flooded_groups_quotes_are_only_those_of_the_items_laid_out_whole(self) -> None:
        """#2284 review: 500 authored rows still sent 500 quote lines after their items were cut."""
        items = {n: _flood_row(n) for n in range(1, 501)}
        quotes = [
            QuoteSpan(
                id=f"q{n}",
                text=f"words {n}",
                author="Dan",
                source="linear",
                app="Linear",
                item_id=n,
            )
            for n in range(1, 501)
        ]
        pool = FactPool(
            items=items, series=[], quotes=quotes, goals=[], context=CONTEXT, criteria={}
        )

        shown = [int(line.split(".")[0]) for line in item_lines(pool) if "x" * 150 in line]
        block = pool_block(pool)

        assert 0 < len(shown) < 500
        assert all(f'on item {n}: "words {n}"' in block for n in shown)
        assert block.count(", in Linear, on item ") == len(shown)
        assert len(block) < BRIEF_GROUP_LINES_CHARS + BRIEF_GROUP_TITLES_CHARS + 6000

    def test_a_must_show_item_keeps_its_quote_whatever_floods_its_group(self) -> None:
        items = {n: _flood_row(n) for n in range(1, 501)}
        items[501] = _flood_row(501, must_show=MustShowReason.REAL_PROBLEM)
        quote = QuoteSpan(
            id="q501", text="it is down", author="Dan", source="linear", app="Linear", item_id=501
        )
        pool = FactPool(
            items=items, series=[], quotes=[quote], goals=[], context=CONTEXT, criteria={}
        )

        assert 'on item 501: "it is down"' in pool_block(pool)

    def test_a_group_whose_only_item_is_too_long_to_list_still_says_how_many_it_holds(self) -> None:
        items = {1: _flood_row(1, title="t" * (BRIEF_GROUP_LINES_CHARS + BRIEF_GROUP_TITLES_CHARS))}
        pool = FactPool(items=items, series=[], quotes=[], goals=[], context=CONTEXT, criteria={})

        [group] = group_lines(pool)

        assert group.startswith("G1 | Linear | items ")
        assert "1 more" in group

    def test_each_unsaid_group_is_resent_under_its_app_with_its_own_items_only(self) -> None:
        items = {
            1: _flood_row(1),
            2: _flood_row(2),
            3: _flood_row(3, source="slack", app="Slack", title="#ops page"),
            4: _flood_row(4, source="slack", app="Slack", title="#ops other"),
        }
        pool = FactPool(items=items, series=[], quotes=[], goals=[], context=CONTEXT, criteria={})

        resent = unsaid_facts(["G1", "G2"], pool).split("\n")

        assert resent[0] == "G1 (Linear):"
        assert resent[3] == "G2 (Slack):"
        assert [line.split(". ")[0] for line in resent[1:3]] == ["1", "2"]
        assert [line.split(". ")[0] for line in resent[4:]] == ["3", "4"]

    def test_an_unsaid_group_of_one_item_is_named_by_that_item(self) -> None:
        items = {1: _flood_row(1)}
        pool = FactPool(items=items, series=[], quotes=[], goals=[], context=CONTEXT, criteria={})

        assert unsaid_facts(["G1"], pool).split("\n")[0] == "G1 (Linear):"

    def test_a_flooded_group_left_unsaid_is_resent_within_the_same_share(self) -> None:
        """#2284 review: the coverage rewrite sent every one of an unsaid group's 500 rows whole."""
        items = {n: _flood_row(n) for n in range(1, 501)}
        pool = FactPool(items=items, series=[], quotes=[], goals=[], context=CONTEXT, criteria={})

        resent = unsaid_facts(["G1"], pool)

        assert len(resent) < BRIEF_GROUP_LINES_CHARS + BRIEF_GROUP_TITLES_CHARS + 500
        assert "not listed: sum them up" in resent

    def test_each_part_with_nothing_in_it_says_none(self) -> None:
        pool = FactPool(items={}, series=[], quotes=[], goals=[], context=CONTEXT, criteria={})

        assert pool_block(pool).split("\n")[1:] == [
            "(none)",
            "GROUPS",
            "(none)",
            "SERIES",
            "(none)",
            "QUOTES",
            "(none)",
            "GOALS",
            "(none)",
        ]

    def test_the_items_part_opens_by_saying_what_each_state_means(self) -> None:
        pool = FactPool(items={}, series=[], quotes=[], goals=[], context=CONTEXT, criteria={})

        assert pool_block(pool).split("\n")[0] == (
            "ITEMS (done by GAIA / done by the user / closed: finished since Tue Nov 10, 5:30 AM,"
            " by whoever its state names; in progress: GAIA is working on it; open: GAIA's work"
            " that is not being worked on now, its line says where it stands; waiting on you:"
            " needs the user; failed: broke and needs the user; note: news that needs nothing;"
            " found by its scout: a row from one of the user's apps, its line says how the app"
            " shows it, and that app's criteria decide whether it needs the user;"
            " on their list, undated: an undated todo of their own, never news and never the"
            " lead. An item marked already shown, still open was already shown, unchanged: not"
            " news, so it never leads)"
        )

    async def test_several_items_each_take_a_line(self, stores: Stores) -> None:
        reads = await _reads()
        pool = FactPool(
            items=reads.items, series=[], quotes=[], goals=[], context=CONTEXT, criteria={}
        )

        lines = pool_block(pool).split("\n")

        assert lines[1:4] == [
            "1. [Gmail] found by its scout: Re: Series A term sheet | names Maya Chen"
            " (the app does not say their part in it) | GAIA can only read Gmail: no offer on it",
            "2. [Stripe] waiting on you: "
            + reads.items[2].title
            + " | GAIA can only read Stripe: no offer on it",
            "3. [Google Calendar] calendar event: Board call"
            " | GAIA can only read Google Calendar: no offer on it",
        ]


class TestSeriesAndGoalLines:
    def test_a_series_without_a_unit_names_none(self) -> None:
        series = DataSeries(
            id="s",
            label="Runs",
            unit=None,
            source="gaia",
            app="GAIA",
            shape=SeriesShape.CATEGORICAL,
            points=[SeriesPoint(x="Done", y=1)],
        )

        assert series_line(series, date(2026, 11, 11)).split(" | ")[1] == (
            "Runs (GAIA), categorical of 1 points"
        )

    def test_a_categorical_series_joins_its_points_with_a_middle_dot(self) -> None:
        series = DataSeries(
            id="s",
            label="Mail",
            unit="emails",
            source="gmail",
            app="Gmail",
            shape=SeriesShape.CATEGORICAL,
            points=[SeriesPoint(x="Junk", y=3), SeriesPoint(x="News", y=2)],
        )

        assert series_line(series, date(2026, 11, 11)).split(" | ")[2] == (
            "by category: Junk 3 · News 2"
        )

    def test_a_time_series_joins_its_days_with_a_middle_dot(self) -> None:
        series = DataSeries(
            id="s",
            label="Hours",
            unit="hours",
            source="googlecalendar",
            app="Google Calendar",
            shape=SeriesShape.TIME_SERIES,
            points=[SeriesPoint(x="2026-11-10", y=1), SeriesPoint(x="2026-11-11", y=2)],
        )

        assert series_line(series, date(2026, 11, 11)).split(" | ")[2] == (
            "per day: Tue Nov 10 1 · Wed Nov 11 (today) 2"
        )

    def test_a_goal_with_no_linked_todo_says_so(self) -> None:
        goal = GoalState(id="g1", statement="Ship", done=0, open=0)

        assert goal_line(goal) == 'g1 | "Ship" | no todo names what it is about'

    def test_a_goal_says_who_finished_its_work_and_what_is_stuck(self) -> None:
        goal = GoalState(
            id="g2",
            statement="Close the Atlas round",
            done=4,
            done_by_gaia=1,
            done_by_you=2,
            open=2,
            linked=["Atlas deck", "Atlas model", "Atlas memo", "Atlas data room", "Atlas pricing"],
            stalled=["Atlas pricing", "Atlas press"],
        )

        assert goal_line(goal) == (
            'g2 | "Close the Atlas round" | linked todos: 4 finished (1 by GAIA,'
            " 2 by the user, 1 by an event, or no one recorded), 2 open: Atlas deck; Atlas model;"
            " Atlas memo; Atlas data room; Atlas pricing | stuck a week or more: Atlas pricing;"
            " Atlas press"
        )

    def test_a_goal_with_nothing_finished_names_no_one_and_says_since_when(self) -> None:
        goal = GoalState(
            id="g1",
            statement="Ship",
            done=0,
            since="2026-11-05",
            open=1,
            linked=["Ship the beta"],
        )

        assert goal_line(goal) == (
            'g1 | "Ship" | linked todos: 0 finished since Thu Nov 5, 1 open: Ship the beta'
        )


_SIGNAL = Signal(
    integration_id="linear", app="Linear", external_id="ENG-2", kind="issue", title="ENG-2 retries"
)


def _flood_row(n: int, **fields: object) -> BriefCandidate:
    return BriefCandidate.model_validate(
        {
            "origin": "app_signal",
            "source": "linear",
            "app": "Linear",
            "state": "you",
            "title": f"ENG-{n} retries",
            "detail": "x" * 150,
        }
        | fields
    )
