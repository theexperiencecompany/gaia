"""Repairing a composition: what code decides alone is enforced, and what still breaks is dropped or rebuilt."""

from datetime import UTC, date, datetime

import pytest
from tests.briefing_helpers import user_clock

from app.constants.briefing import (
    BriefAction,
    BriefOutcome,
)
from app.models.brief_candidate_models import BriefCandidate, CandidateOrigin, MustShowReason
from app.models.brief_composition_models import (
    BriefComposition,
    ChartKind,
    ComposedBlock,
    ComposedChart,
    ComposedItem,
    ComposedItems,
    ComposedLead,
    ComposedNote,
)
from app.models.brief_item_models import GroupState, ItemState
from app.models.brief_pool_models import DataSeries, SeriesPoint, SeriesShape
from app.services.briefing.composition.repair import repaired
from app.services.briefing.fact_pool.pool import FactPool, PoolContext

_CONTEXT = PoolContext(
    reader="Ada",
    clock=user_clock("Asia/Kolkata", date(2026, 11, 11)),
    calendar=0,
    calendar_span="today",
    done_since=datetime(2026, 11, 10, tzinfo=UTC),
    recent_openings=[],
)
_MEETINGS = DataSeries(
    id="meetings",
    label="Meeting hours",
    unit="hours",
    source="googlecalendar",
    app="Google Calendar",
    shape=SeriesShape.TIME_SERIES,
    points=[SeriesPoint(x=f"2026-11-{d:02d}", y=d % 3) for d in range(5, 12)],
)
NOTE = ComposedNote(kind="note", text="A light day.", covers=[])
#: Two full groups' worth of items: as many as the old ten-item page budget held.
_FULL = 10


def _candidate(title: str, **fields: object) -> BriefCandidate:
    return BriefCandidate.model_validate(
        {
            "origin": CandidateOrigin.TRACKED,
            "source": "gaia",
            "app": "GAIA",
            "state": "you",
            "title": title,
            "gaia_acts": True,
        }
        | fields
    )


def _pool(*candidates: BriefCandidate) -> FactPool:
    return FactPool(
        items=dict(enumerate(candidates, start=1)),
        series=[_MEETINGS],
        quotes=[],
        goals=[],
        context=_CONTEXT,
        criteria={},
    )


def _item(
    item_id: int,
    *,
    action: BriefAction | None = BriefAction.REVIEW,
    outcome: BriefOutcome | None = None,
    title: str | None = None,
) -> ComposedItem:
    return ComposedItem(
        id=item_id, action=action, outcome=outcome, title=title or f"Ask {item_id}", detail=None
    )


def _group(
    *items: ComposedItem,
    state: GroupState = GroupState.NEEDS_YOU,
    heading: str = "Waiting on you",
) -> ComposedItems:
    return ComposedItems(kind="items", state=state, heading=heading, items=list(items))


def _lead(item: ComposedItem) -> ComposedLead:
    return ComposedLead(kind="lead", item=item)


def _chart(title: str) -> ComposedChart:
    return ComposedChart(
        kind="chart",
        chart=ChartKind.LINE,
        series_ids=["meetings"],
        title=title,
        takeaway="Busy week.",
    )


def _of(*blocks: ComposedBlock) -> BriefComposition:
    return BriefComposition(blocks=list(blocks))


#: Fifteen plain asks, more than one brief can place.
MANY = _pool(*(_candidate(f"Ask {n}") for n in range(1, 16)))


class TestTheProducersSide:
    def test_an_action_the_producer_named_replaces_what_the_model_said(self) -> None:
        pool = _pool(_candidate("Expense report", action=BriefAction.APPROVE))
        said = _item(1, action=None, outcome=BriefOutcome.FINISHED)

        assert repaired(_of(_group(said)), pool) == _of(
            _group(_item(1, action=BriefAction.APPROVE, outcome=None))
        )

    def test_an_outcome_the_producer_named_replaces_what_the_model_said(self) -> None:
        pool = _pool(
            _candidate("Weekly update", state=ItemState.LOOKBACK, outcome=BriefOutcome.SENT)
        )
        said = _item(1, action=BriefAction.REPLY)

        assert repaired(_of(_group(said, state=GroupState.DONE)), pool) == _of(
            _group(_item(1, action=None, outcome=BriefOutcome.SENT), state=GroupState.DONE)
        )

    def test_a_lead_takes_its_producers_action(self) -> None:
        pool = _pool(_candidate("Expense report", action=BriefAction.APPROVE))

        assert repaired(_of(_lead(_item(1, action=BriefAction.REPLY))), pool) == _of(
            _lead(_item(1, action=BriefAction.APPROVE))
        )

    def test_a_group_takes_the_state_its_items_now_share(self) -> None:
        pool = _pool(_candidate("Expense report", action=BriefAction.APPROVE))
        said = _item(1, action=None, outcome=BriefOutcome.FINISHED)

        (group,) = repaired(_of(_group(said, state=GroupState.DONE)), pool).blocks

        assert isinstance(group, ComposedItems)
        assert group.state is GroupState.NEEDS_YOU

    def test_news_that_needs_nothing_is_worth_knowing_never_done(self) -> None:
        """Live brief, Dec 11: a stopped deployment has nowhere to stand but a note's prose."""
        pool = _pool(_candidate("Deployment #6 stopped", state=ItemState.NOTE))
        said = _item(1, action=None, outcome=BriefOutcome.CHANGED)

        (group,) = repaired(_of(_group(said, state=GroupState.DONE)), pool).blocks

        assert isinstance(group, ComposedItems)
        assert group.state is GroupState.WORTH_KNOWING

    def test_a_group_whose_items_differ_keeps_its_declared_state(self) -> None:
        pool = _pool(_candidate("Ask"), _candidate("Done", state=ItemState.LOOKBACK))
        mixed = _group(
            _item(1), _item(2, action=None, outcome=BriefOutcome.FINISHED), state=GroupState.DONE
        )

        assert repaired(_of(mixed), pool) == _of(mixed)


class TestTheLead:
    def test_a_lead_after_another_block_is_dropped_and_what_follows_is_kept(self) -> None:
        composition = _of(NOTE, _lead(_item(1)), _group(_item(2)))

        assert repaired(composition, MANY) == _of(NOTE, _group(_item(2)))

    def test_a_lead_on_an_item_the_pool_lacks_is_dropped(self) -> None:
        assert repaired(_of(_lead(_item(99)), _group(_item(1))), MANY) == _of(_group(_item(1)))

    def test_an_item_placed_in_two_groups_stays_in_the_first(self) -> None:
        composition = _of(_group(_item(1), _item(2)), _group(_item(2), _item(3), heading="Money"))

        assert repaired(composition, MANY) == _of(
            _group(_item(1), _item(2)), _group(_item(3), heading="Money")
        )

    def test_a_leads_item_is_not_placed_again(self) -> None:
        composition = _of(_lead(_item(1)), _group(_item(1), _item(2)))

        assert repaired(composition, MANY) == _of(_lead(_item(1)), _group(_item(2)))

    def test_an_item_placed_twice_in_one_group_under_another_title_stays_once(self) -> None:
        composition = _of(_group(_item(1), _item(1, title="Ask one again")))

        assert repaired(composition, MANY) == _of(_group(_item(1)))

    def test_an_item_the_pool_lacks_is_dropped_and_the_rest_of_its_group_kept(self) -> None:
        assert repaired(_of(_group(_item(99), _item(1))), MANY) == _of(_group(_item(1)))

    def test_a_second_item_the_composer_titles_as_an_earlier_one_is_dropped(self) -> None:
        """Replay: two todos from Mercury's repeated email both read "Mercury application questions"."""
        mercury = "Mercury application questions"
        composition = _of(
            _lead(_item(1, title=mercury)),
            _group(_item(2), _item(3, title=f" {mercury.upper()} ")),
        )

        assert repaired(composition, MANY) == _of(_lead(_item(1, title=mercury)), _group(_item(2)))


class TestOneHeading:
    def test_two_groups_of_one_state_under_one_heading_are_one_group_where_the_first_stood(
        self,
    ) -> None:
        """Dhruv 11-03/04: two needs-you groups both read "Replies waiting on you"."""
        composition = _of(
            _group(_item(1)), _group(_item(2), heading="Money"), _group(_item(3), _item(4))
        )

        assert repaired(composition, MANY) == _of(
            _group(_item(1), _item(3), _item(4)), _group(_item(2), heading="Money")
        )

    def test_groups_of_two_states_or_past_what_a_group_holds_stay_apart(self) -> None:
        done = _item(4, action=None, outcome=BriefOutcome.FINISHED)
        composition = _of(
            _group(_item(1), _item(2), _item(3)),
            _group(done, state=GroupState.DONE),
            _group(_item(5), _item(6), _item(7)),
        )

        assert repaired(composition, MANY) == composition

    def test_two_groups_under_one_heading_that_just_fill_a_group_are_one_group(self) -> None:
        composition = _of(_group(_item(1), _item(2), _item(3)), _group(_item(4), _item(5)))

        assert repaired(composition, MANY) == _of(
            _group(_item(1), _item(2), _item(3), _item(4), _item(5))
        )


APPROVAL = _candidate(
    "Connect integration",
    origin=CandidateOrigin.APPROVAL,
    action=BriefAction.APPROVE,
)
PLACED_APPROVAL = ComposedItems(
    kind="items",
    state=GroupState.NEEDS_YOU,
    heading="To approve",
    items=[_item(2, action=BriefAction.APPROVE, title="Connect integration")],
)


class TestThePageBudget:
    @pytest.mark.regression
    def test_no_item_the_composer_placed_is_cut_for_a_page_budget(self) -> None:
        """Regression: a brief cut every item past ten, so needs-you work went unsaid."""
        composition = _of(
            _lead(_item(1)),
            _group(*(_item(n) for n in range(2, 7))),
            _group(*(_item(n) for n in range(7, 12))),
        )

        assert repaired(composition, MANY) == composition

    def test_a_group_left_with_nothing_is_dropped_and_what_follows_is_kept(self) -> None:
        composition = _of(_group(_item(98), _item(99)), NOTE)

        assert repaired(composition, MANY) == _of(NOTE)

    def test_charts_past_the_cap_are_dropped_and_other_blocks_are_not_counted(self) -> None:
        composition = _of(_chart("First"), NOTE, _chart("Second"), _chart("Third"), NOTE)

        assert repaired(composition, MANY) == _of(_chart("First"), NOTE, _chart("Second"), NOTE)


class TestCodeWritesNothing:
    """Founder rule: code never places or words an item; what the composer leaves out goes back to it."""

    def test_a_must_show_item_the_composer_left_out_is_not_placed_by_code(self) -> None:
        pool = _pool(
            _candidate("Deploy failed", must_show=MustShowReason.FAILED), _candidate("Other")
        )

        assert repaired(_of(_group(_item(2))), pool) == _of(_group(_item(2)))

    def test_a_must_show_item_titled_like_an_earlier_item_is_kept(self) -> None:
        pool = _pool(_candidate("Deploy"), _candidate("Deploy", must_show=MustShowReason.FAILED))
        composition = _of(_group(_item(1, title="Deploy"), _item(2, title="Deploy")))

        assert repaired(composition, pool) == composition
