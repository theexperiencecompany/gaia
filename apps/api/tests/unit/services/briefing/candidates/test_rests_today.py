"""rests_today: a daily holds back an overdue repeat shown lately, never one it must show."""

from datetime import UTC, date, datetime

from tests.briefing_helpers import user_clock

from app.models.brief_candidate_models import BriefCandidate, CandidateOrigin
from app.models.brief_item_models import ItemState
from app.models.scout_models import SignalMemoryDocument
from app.services.briefing.candidates.memory import rests_today

_CLOCK = user_clock("UTC", date(2026, 11, 11))


def _overdue_repeat(state: ItemState) -> BriefCandidate:
    return BriefCandidate(
        origin=CandidateOrigin.TRACKED,
        source="gaia",
        app="GAIA",
        state=state,
        title="Thing",
        due_at=datetime(2026, 11, 8, 9, tzinfo=UTC),
        memory=SignalMemoryDocument(
            user_id="u",
            integration_id="gaia",
            external_id="todo:1",
            times_shown=2,
            last_shown=datetime(2026, 11, 10, 9, tzinfo=UTC),
        ),
    )


def test_an_overdue_repeat_shown_yesterday_rests() -> None:
    assert rests_today(_overdue_repeat(ItemState.YOU), _CLOCK)


def test_a_failure_never_rests() -> None:
    assert not rests_today(_overdue_repeat(ItemState.FAILED), _CLOCK)


def test_an_item_with_no_due_day_no_memory_or_no_last_shown_never_rests() -> None:
    item = _overdue_repeat(ItemState.YOU)

    assert not rests_today(item.model_copy(update={"due_at": None}), _CLOCK)
    assert not rests_today(item.model_copy(update={"memory": None}), _CLOCK)
    assert item.memory is not None
    unshown = item.memory.model_copy(update={"last_shown": None})
    assert not rests_today(item.model_copy(update={"memory": unshown}), _CLOCK)
