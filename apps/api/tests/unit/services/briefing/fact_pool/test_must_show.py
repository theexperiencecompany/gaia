"""What the brief must show: failures and what falls due today, marked on the fact itself."""

from datetime import UTC, date, datetime

from tests.briefing_helpers import user_clock

from app.models.brief_candidate_models import BriefCandidate, CandidateOrigin
from app.models.brief_item_models import ItemState
from app.services.briefing.fact_pool.must_show import marked_must_show

_CLOCK = user_clock("UTC", date(2026, 11, 11))


def _candidate(state: ItemState, **fields: object) -> BriefCandidate:
    return BriefCandidate.model_validate(
        {
            "origin": CandidateOrigin.TRACKED,
            "source": "gaia",
            "app": "GAIA",
            "state": state,
            "title": "Thing",
        }
        | fields
    )


def test_a_failure_and_a_deadline_today_are_marked_and_the_rest_are_not() -> None:
    today = datetime(2026, 11, 11, 15, tzinfo=UTC)
    items = {
        1: _candidate(ItemState.FAILED),
        2: _candidate(ItemState.YOU, due_at=today),
        3: _candidate(ItemState.YOU, due_at=datetime(2026, 11, 12, 1, tzinfo=UTC)),
        4: _candidate(ItemState.YOU),
        5: _candidate(ItemState.LOOKBACK, due_at=today),
        6: _candidate(ItemState.GAIA, due_at=today),
        7: _candidate(ItemState.YOU, due_at=today, origin=CandidateOrigin.APP_SIGNAL),
        8: _candidate(ItemState.YOU, due_at=today, origin=CandidateOrigin.OWN_TODO),
    }

    marked = marked_must_show(items, _CLOCK)

    assert [i for i, c in marked.items() if c.must_show] == [1, 2, 8]
