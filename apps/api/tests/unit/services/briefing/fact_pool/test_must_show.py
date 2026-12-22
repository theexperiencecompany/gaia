"""What the brief must show: failures and what falls due today, marked on the fact itself."""

from datetime import UTC, date, datetime

from tests.briefing_helpers import user_clock

from app.constants.briefing import BRIEF_MUST_SHOW_LIMIT, BriefAction
from app.models.brief_candidate_models import BriefCandidate, CandidateOrigin, MustShowReason
from app.models.brief_item_models import ItemState
from app.models.scout_models import SignalImportance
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

    assert {i: c.must_show for i, c in marked.items() if c.must_show} == {
        1: MustShowReason.FAILED,
        2: MustShowReason.DUE_TODAY,
        8: MustShowReason.DUE_TODAY,
    }


def test_a_reply_owed_an_important_row_and_an_approval_show_while_they_are_news() -> None:
    owed = {"origin": CandidateOrigin.TRACKED, "source": "gmail", "action": BriefAction.REPLY}
    items = {
        1: _candidate(ItemState.YOU, **owed),
        2: _candidate(ItemState.YOU, **owed, seen_before=True),
        3: _candidate(ItemState.YOU, **{**owed, "action": BriefAction.REVIEW}),
        4: _candidate(ItemState.YOU, origin=CandidateOrigin.APPROVAL),
        5: _candidate(
            ItemState.YOU, origin=CandidateOrigin.APP_SIGNAL, importance=SignalImportance.HIGH
        ),
        6: _candidate(ItemState.YOU, origin=CandidateOrigin.APP_SIGNAL),
        7: _candidate(ItemState.YOU, **{**owed, "source": "gaia"}),
    }

    marked = marked_must_show(items, _CLOCK)

    assert {i: c.must_show for i, c in marked.items() if c.must_show} == {
        1: MustShowReason.PERSON_WAITING,
        4: MustShowReason.APPROVAL,
        5: MustShowReason.REAL_PROBLEM,
    }


def test_no_more_must_show_items_are_marked_than_one_brief_can_place() -> None:
    """#2284 review: 36 unseen approvals were all must-show, so no composition could ever pass."""
    approvals = {
        i: _candidate(ItemState.YOU, origin=CandidateOrigin.APPROVAL) for i in range(1, 37)
    }
    items = {**approvals, 37: _candidate(ItemState.FAILED)}

    marked = marked_must_show(items, _CLOCK)

    shown = [i for i, c in marked.items() if c.must_show]
    assert len(shown) == BRIEF_MUST_SHOW_LIMIT
    assert 37 in shown and shown[:-1] == list(range(1, BRIEF_MUST_SHOW_LIMIT))
    assert len(marked) == len(items)
