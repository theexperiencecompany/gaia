"""What the writer is told about each signal: its memory as of before today, and the move."""

from datetime import UTC, datetime, timedelta
import importlib
from types import ModuleType
from unittest.mock import AsyncMock, call
from zoneinfo import ZoneInfo

import pytest
from tests.factories import make_user_id

from app.constants.briefing import BriefOutcome
from app.db.repositories.signal_memory import signal_memory_repository
from app.models import scout_models
from app.models.brief_item_models import ItemState
from app.models.scout_models import (
    PeopleRole,
    RememberedSignal,
    ScoutOutcome,
    ScoutResult,
    Signal,
    SignalImportance,
    SignalMemoryDocument,
)
from app.models.user_models import UserDocument
from app.services.briefing.candidates.app_signals import app_signal_candidates
from app.services.briefing.clock import UserClock
from app.services.briefing.fact_pool.render import item_line
from app.services.briefing.scouts import memory as scout_memory, service as scout_service
from app.services.briefing.scouts.facts import memory_note
from app.services.briefing.scouts.memory import remember

USER_ID = make_user_id()
NOW = datetime(2026, 10, 22, 6, 0, tzinfo=UTC)
CLOCK = UserClock(tz=ZoneInfo("UTC"), now_local=NOW)


def _signal(external_id: str, *, app: str = "Linear", state: str | None = "Todo") -> Signal:
    return Signal(
        integration_id=app.lower(),
        app=app,
        external_id=external_id,
        kind="issue",
        title=f"Issue {external_id}",
        state=state,
    )


def _memory(
    external_id: str,
    *,
    first_seen: datetime = NOW,
    times_shown: int = 0,
    last_shown: datetime | None = None,
    last_state: str | None = None,
) -> SignalMemoryDocument:
    return SignalMemoryDocument(
        user_id=USER_ID,
        integration_id="linear",
        external_id=external_id,
        first_seen=first_seen,
        times_shown=times_shown,
        last_shown=last_shown,
        last_state=last_state,
    )


def _gone_module() -> ModuleType:
    """Load the gone-rows module when a test needs it, so the regression tests still collect where it does not exist."""
    return importlib.import_module("app.services.briefing.candidates.gone")


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> dict[str, AsyncMock]:
    seams = {
        "find_for": AsyncMock(return_value=[]),
        "record_seen": AsyncMock(),
        "record_signals": AsyncMock(),
        "find_gone_since": AsyncMock(return_value=[]),
    }
    for name, mock in seams.items():
        monkeypatch.setattr(signal_memory_repository, name, mock)
    return seams


class TestRemember:
    async def test_each_signal_carries_its_memory_from_before_today(
        self, store: dict[str, AsyncMock]
    ) -> None:
        moved, same, new = _signal("1", state="Done"), _signal("2"), _signal("3")
        store["find_for"].return_value = [
            _memory("1", last_state="Todo", times_shown=2),
            _memory("2", last_state="Todo"),
        ]

        remembered = await remember(USER_ID, [moved, same, new], NOW)

        assert [(r.signal.external_id, r.previous_state) for r in remembered] == [
            ("1", "Todo"),
            ("2", None),
            ("3", None),
        ]
        assert remembered[0].memory is not None and remembered[0].memory.times_shown == 2
        assert remembered[2].memory is None
        store["find_for"].assert_awaited_once_with(USER_ID, [moved, same, new])
        store["record_signals"].assert_awaited_once_with(USER_ID, [moved, same, new], NOW)


def _line(remembered: RememberedSignal, clock: UserClock = CLOCK) -> str:
    """Say one signal as both the composition and the voice read it."""
    [candidate] = app_signal_candidates([remembered], clock, ())
    return item_line(1, candidate, clock)


_READ_ONLY = "GAIA can only read Linear: no offer on it"


class TestASignalsLine:
    def test_a_signal_says_its_kind_state_and_memory(self) -> None:
        remembered = RememberedSignal(
            signal=_signal("9").model_copy(update={"importance": SignalImportance.HIGH}),
            memory=_memory("9", first_seen=NOW - timedelta(days=1)),
            previous_state="Backlog",
        )

        assert _line(remembered) == (
            "1. [Linear] found by its scout, important: Issue 9 | issue | Linear shows it as Todo"
            " | first seen yesterday, never mentioned, moved from Backlog to Todo | " + _READ_ONLY
        )

    @pytest.mark.regression
    def test_a_date_says_what_it_means_beside_due(self) -> None:
        """Regression: "due Tue Nov 24" on a lead was its next follow-up, and read as a reply's age."""
        signal = _signal("6").model_copy(
            update={
                "due_at": datetime(2026, 10, 24, 17, 0, tzinfo=UTC),
                "due_label": "next follow-up scheduled",
            }
        )

        assert "| due Sat Oct 24 (next follow-up scheduled) |" in _line(
            RememberedSignal(signal=signal)
        )

    def test_every_detail_a_signal_carries_is_on_its_line(self) -> None:
        signal = _signal("5").model_copy(
            update={
                "due_at": datetime(2026, 10, 24, 17, 0, tzinfo=UTC),
                "people": ["Priya", "Sam"],
                "url": "https://linear.app/acme/issue/ENG-5",
                "why": "blocks the release",
            }
        )
        remembered = RememberedSignal(
            signal=signal, memory=_memory("5", times_shown=0, last_shown=NOW)
        )

        assert _line(remembered) == (
            "1. [Linear] found by its scout: Issue 5 | issue | Linear shows it as Todo"
            " | why: blocks the release"
            " | first seen today, never mentioned | due Sat Oct 24"
            " | names Priya, Sam (the app does not say their part in it) | linkable | " + _READ_ONLY
        )

    def test_the_people_an_app_names_are_said_in_the_part_it_gives_them(self) -> None:
        signal = _signal("7").model_copy(
            update={"people": ["Priya", "Sam"], "people_role": PeopleRole.ASSIGNEE}
        )

        assert "| assignee: Priya, Sam |" in _line(RememberedSignal(signal=signal))

    def test_the_person_who_is_the_user_is_marked_so_the_voice_says_you(self) -> None:
        signal = _signal("7").model_copy(
            update={
                "people": ["Aryan", "Sam"],
                "people_role": PeopleRole.REVIEWER,
                "people_you": ["Aryan"],
            }
        )

        assert "| reviewer: Aryan (this is the user: say you, never their name), Sam |" in _line(
            RememberedSignal(signal=signal)
        )

    def test_a_sighting_stamped_after_now_still_reads_as_today(self) -> None:
        later = NOW + timedelta(hours=2)
        remembered = RememberedSignal(
            signal=_signal("6"),
            memory=_memory("6", first_seen=later, times_shown=1, last_shown=later),
        )

        assert "| first seen today, mentioned 1 time(s), last today |" in _line(remembered)


class TestDaysAreTheUsers:
    def test_ago_and_due_dates_are_counted_on_the_users_own_days(self) -> None:
        """Regression: a Kolkata user's item created at 1:30 AM local read as created yesterday."""
        kolkata = ZoneInfo("Asia/Kolkata")
        clock = UserClock(tz=kolkata, now_local=NOW.astimezone(kolkata))
        signal = _signal("11").model_copy(
            update={
                "created_at": datetime(2026, 10, 21, 20, 0, tzinfo=UTC),
                "due_at": datetime(2026, 10, 22, 19, 0, tzinfo=UTC),
            }
        )

        line = _line(RememberedSignal(signal=signal), clock)

        assert "| due Fri Oct 23 |" in line
        assert "| new: created today |" in line


class TestWhatIsNew:
    """A first sighting is new only when the app dates the item's creation inside the last day."""

    def test_an_old_item_seen_for_the_first_time_is_not_new(self) -> None:
        signal = _signal("110").model_copy(
            update={
                "created_at": datetime(2025, 6, 18, 9, 0, tzinfo=UTC),
                "updated_at": datetime(2025, 6, 18, 9, 30, tzinfo=UTC),
            }
        )

        note = memory_note(RememberedSignal(signal=signal), CLOCK)

        assert note == (
            "first seen today, created 2025-06-18 (491 days ago), last updated 491 days ago"
        )

    def test_an_item_the_app_dates_only_by_its_last_update_says_that_update(self) -> None:
        """Two GitHub threads updated this week read as undated, so stale issues outranked them."""
        signal = _signal("27213240598").model_copy(update={"updated_at": NOW - timedelta(days=3)})

        assert memory_note(RememberedSignal(signal=signal), CLOCK) == (
            "first seen today, last updated 3 days ago"
        )

    def test_an_item_created_within_the_day_is_new(self) -> None:
        signal = _signal("7").model_copy(update={"created_at": NOW - timedelta(hours=20)})

        assert memory_note(RememberedSignal(signal=signal), CLOCK) == "new: created yesterday"

    def test_an_item_the_app_does_not_date_is_never_called_new(self) -> None:
        assert (
            memory_note(RememberedSignal(signal=_signal("8")), CLOCK)
            == "first seen today, created date unknown"
        )

    def test_an_item_created_a_full_day_ago_is_not_new(self) -> None:
        signal = _signal("9").model_copy(update={"created_at": NOW - timedelta(days=1)})

        assert memory_note(RememberedSignal(signal=signal), CLOCK) == (
            "first seen today, created 2026-10-21 (yesterday)"
        )

    def test_an_item_seen_before_but_never_mentioned_keeps_its_created_date(self) -> None:
        """Replay: an issue created a week before its first brief was voiced as a new one."""
        signal = _signal("12").model_copy(
            update={"created_at": datetime(2026, 10, 14, 4, 30, tzinfo=UTC)}
        )
        remembered = RememberedSignal(
            signal=signal, memory=_memory("12", first_seen=NOW - timedelta(days=1))
        )

        assert memory_note(remembered, CLOCK) == (
            "first seen yesterday, never mentioned, created 2026-10-14 (8 days ago)"
        )


@pytest.mark.regression
@pytest.mark.usefixtures("fake_redis")
async def test_the_rows_a_first_learn_reads_are_its_baseline_and_a_replays_are_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: a first learn's 33h-old Slack alert led the brief as news."""
    results = [
        ScoutResult(
            integration_id="slack",
            app="Slack",
            outcome=ScoutOutcome.LEARNED,
            signals=[_signal("old", app="Slack")],
        ),
        ScoutResult(
            integration_id="linear",
            app="Linear",
            outcome=ScoutOutcome.REPLAYED,
            signals=[_signal("ENG-1")],
        ),
    ]
    monkeypatch.setattr(scout_service, "run_scouts", AsyncMock(return_value=results))
    # Linear was read by earlier briefs; Slack's learn is new.
    first_read = AsyncMock(side_effect=lambda _u, integration_id: integration_id == "slack")
    monkeypatch.setattr(scout_service, "record_first_read", first_read)
    rules_of = AsyncMock(return_value=[])
    monkeypatch.setattr(scout_service, "rules_of", rules_of)
    monkeypatch.setattr(
        scout_service,
        "remember",
        AsyncMock(side_effect=lambda _u, sent, _n: [RememberedSignal(signal=s) for s in sent]),
    )

    signals = await scout_service.scout_signals(
        UserDocument(email="user@example.com", id=USER_ID), NOW
    )

    assert [(r.signal.external_id, r.baseline) for r in signals.remembered] == [
        ("old", True),
        ("ENG-1", False),
    ]
    rules_of.assert_awaited_once_with(USER_ID)


class TestWhatChangedSinceTheLastBrief:
    """Founder ask (Dec 16): a row's due date, title, assignee and amount moves are said, not just its state."""

    @staticmethod
    def _row(**fields: object) -> Signal:
        return _signal("9").model_copy(update=fields)

    @staticmethod
    def _held(**fields: object) -> SignalMemoryDocument:
        held = {"last_title": "Issue 9", "last_state": "Todo"} | fields
        return _memory("9").model_copy(update=held)

    def test_a_moved_due_date_a_retitle_a_reassignment_and_a_new_amount_are_each_noted(
        self,
    ) -> None:
        was = datetime(2026, 10, 23, 9, tzinfo=UTC)
        now = datetime(2026, 10, 26, 9, tzinfo=UTC)
        held = self._held(
            last_due_at=was, last_title="Old name", last_assignees=["Ana"], last_amount=120.0
        )
        row = self._row(
            due_at=now,
            people=["Bo"],
            people_role=PeopleRole.ASSIGNEE,
            amount=85.0,
            amount_unit="USD",
        )

        remembered = RememberedSignal(
            signal=row, memory=held, previous=scout_memory.changes(row, held)
        )
        [found] = app_signal_candidates([remembered], CLOCK, ())

        assert remembered.previous == scout_models.SignalChanges(
            due_at=was, title="Old name", assignees=["Ana"], amount=120.0
        )
        assert found.moved and found.is_news
        for said in (
            "due moved from Fri Oct 23 to Mon Oct 26",
            "retitled from Old name",
            "reassigned from Ana to Bo",
            "amount was 120 USD, now 85 USD",
        ):
            assert said in " | ".join(found.changes)

    def test_a_cleared_due_date_is_said_and_nothing_else_changed_is_no_change(self) -> None:
        was = datetime(2026, 10, 23, 9, tzinfo=UTC)
        held = self._held(last_due_at=was)
        row = self._row()

        remembered = RememberedSignal(
            signal=row, memory=held, previous=scout_memory.changes(row, held)
        )
        [found] = app_signal_candidates([remembered], CLOCK, ())

        assert remembered.previous == scout_models.SignalChanges(due_at=was)
        assert "no longer has a due date (was Fri Oct 23)" in " | ".join(found.changes)
        assert "due moved" not in " | ".join(found.changes)
        assert scout_memory.changes(self._row(), self._held()) is None

    def test_a_kept_due_date_and_a_first_due_date_are_no_due_change(self) -> None:
        due = datetime(2026, 10, 26, 9, tzinfo=UTC)
        held = self._held(last_title="Old name", last_due_at=due)
        row = self._row(due_at=due)

        remembered = RememberedSignal(
            signal=row, memory=held, previous=scout_memory.changes(row, held)
        )
        [found] = app_signal_candidates([remembered], CLOCK, ())

        assert remembered.previous == scout_models.SignalChanges(title="Old name")
        assert "due moved" not in " | ".join(found.changes)
        assert "no longer has a due date" not in " | ".join(found.changes)
        assert scout_memory.changes(self._row(due_at=due), self._held()) is None

    def test_the_same_assignees_listed_in_another_order_are_no_reassignment(self) -> None:
        """Regression: [Ana, Bo] then [Bo, Ana] read as "reassigned from Ana, Bo to Bo, Ana"."""
        held = self._held(last_assignees=["Ana", "Bo"])
        row = self._row(people=["Bo", "Ana"], people_role=PeopleRole.ASSIGNEE)

        assert scout_memory.changes(row, held) is None

    def test_the_question_a_rows_call_answers_is_in_its_line(self) -> None:
        row = self._row(question=scout_models.LearnQuestion.BROKEN)
        remembered = RememberedSignal(signal=row, memory=self._held(), previous=None)

        [found] = app_signal_candidates([remembered], CLOCK, ())

        assert found.detail is not None
        assert "answers: what is broken or at risk" in found.detail

    def test_several_assignees_and_a_unitless_amount_read_plainly(self) -> None:
        held = self._held(last_assignees=["Ana", "Cy"], last_amount=3.0)
        row = self._row(people=["Bo", "Di"], people_role=PeopleRole.ASSIGNEE, amount=4.0)

        remembered = RememberedSignal(
            signal=row, memory=held, previous=scout_memory.changes(row, held)
        )
        [found] = app_signal_candidates([remembered], CLOCK, ())

        assert "reassigned from Ana, Cy to Bo, Di" in " | ".join(found.changes)
        assert found.changes[-1] == "amount was 3, now 4"

    def test_an_amount_first_seen_today_is_no_change(self) -> None:
        assert scout_memory.changes(self._row(amount=5.0), self._held()) is None

    def test_a_row_remembered_before_its_fields_were_tracked_has_no_history(self) -> None:
        untracked = _memory("9", last_state="Todo")

        assert scout_memory.changes(self._row(title="Renamed", amount=5.0), untracked) is None

    async def test_remember_carries_each_rows_changes(self, store: dict[str, AsyncMock]) -> None:
        store["find_for"].return_value = [self._held(last_title="Old name")]

        [remembered] = await remember(USER_ID, [self._row()], NOW)

        assert remembered.previous == scout_models.SignalChanges(title="Old name")


@pytest.mark.usefixtures("fake_redis")
@pytest.mark.parametrize(
    ("outcome", "complete", "marked"),
    [
        (ScoutOutcome.REPLAYED, True, True),
        (ScoutOutcome.REPLAYED, False, False),
        (ScoutOutcome.LEARNED, True, False),
    ],
    ids=["complete-replay", "page-may-hold-more", "first-read"],
)
async def test_only_a_complete_replay_marks_its_unreturned_rows_gone(
    monkeypatch: pytest.MonkeyPatch, outcome: ScoutOutcome, complete: bool, marked: bool
) -> None:
    """Founder rule (Dec 16): never report "closed" for an app whose read cannot be proven complete."""
    learned = NOW - timedelta(days=3)
    result = ScoutResult(
        integration_id="linear",
        app="Linear",
        outcome=outcome,
        signals=[],
        complete=complete,
        watched_since=learned,
    )
    gone = AsyncMock(return_value=0)
    monkeypatch.setattr(scout_service, "run_scouts", AsyncMock(return_value=[result]))
    monkeypatch.setattr(scout_service, "record_first_read", AsyncMock(return_value=False))
    monkeypatch.setattr(scout_service, "remember", AsyncMock(return_value=[]))
    monkeypatch.setattr(scout_service, "rules_of", AsyncMock(return_value=[]))
    monkeypatch.setattr(signal_memory_repository, "mark_gone", gone)

    await scout_service.scout_signals(UserDocument(email="user@example.com", id=USER_ID), NOW)

    expected = [call(USER_ID, "linear", NOW, NOW, since=learned)]
    assert gone.await_args_list == (expected if marked else [])


async def test_a_row_gone_since_the_last_brief_is_a_one_time_look_back_of_its_app(
    store: dict[str, AsyncMock],
) -> None:
    gone = _memory("ENG-7", last_state="In Review").model_copy(
        update={"last_title": "Auth refactor", "gone_at": NOW, "gone_state": "In Review"}
    )
    store["find_gone_since"].return_value = [gone]

    [found] = await _gone_module().gone_candidates(
        USER_ID, NOW - timedelta(days=1), {"linear": "Linear"}
    )

    store["find_gone_since"].assert_awaited_once_with(USER_ID, NOW - timedelta(days=1))
    assert (found.title, found.app, found.state, found.outcome, found.gone, found.is_news) == (
        "Auth refactor",
        "Linear",
        ItemState.LOOKBACK,
        BriefOutcome.CHANGED,
        True,
        True,
    )
    assert found.detail == (
        "gone from Linear since the last brief (last seen In Review): closed, done or no longer theirs"
    )
    assert found.ref is not None
    assert (found.ref.integration_id, found.ref.external_id) == ("linear", "ENG-7")


async def test_a_gone_row_with_no_state_on_record_was_last_seen_open(
    store: dict[str, AsyncMock],
) -> None:
    store["find_gone_since"].return_value = [_memory("ENG-8").model_copy(update={"gone_at": NOW})]

    [found] = await _gone_module().gone_candidates(
        USER_ID, NOW - timedelta(days=1), {"linear": "Linear"}
    )

    assert found.title == "ENG-8"
    assert found.detail is not None
    assert "(last seen open)" in found.detail


@pytest.mark.regression
@pytest.mark.usefixtures("fake_redis")
async def test_an_apps_first_read_ever_is_never_news_even_by_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dec 16: Manufact's first stamped read was 50 old rows; a connect-time learn leaves the replay first."""
    results = [
        ScoutResult(
            integration_id="manufact",
            app="Manufact",
            outcome=ScoutOutcome.REPLAYED,
            signals=[_signal("dep-6", app="Manufact")],
        )
    ]
    monkeypatch.setattr(scout_service, "run_scouts", AsyncMock(return_value=results))
    monkeypatch.setattr(scout_service, "record_first_read", AsyncMock(return_value=True))
    monkeypatch.setattr(scout_service, "rules_of", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        scout_service,
        "remember",
        AsyncMock(side_effect=lambda _u, sent, _n: [RememberedSignal(signal=s) for s in sent]),
    )

    signals = await scout_service.scout_signals(
        UserDocument(email="user@example.com", id=USER_ID), NOW
    )

    assert [r.baseline for r in signals.remembered] == [True]


async def test_a_gone_row_whose_app_was_not_read_this_run_is_left_for_the_run_that_reads_it(
    store: dict[str, AsyncMock],
) -> None:
    """Regression: a lapsed subscription left a gone row's app out of the run, and its KeyError stopped the brief."""
    gone = _memory("ENG-7", last_state="In Review").model_copy(
        update={"last_title": "Auth refactor", "gone_at": NOW, "gone_state": "In Review"}
    )
    store["find_gone_since"].return_value = [gone]

    assert (
        await _gone_module().gone_candidates(USER_ID, NOW - timedelta(days=1), {"github": "GitHub"})
        == []
    )
