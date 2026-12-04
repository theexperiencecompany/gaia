"""With three or more apps waiting on the user, the brief says each one and none holds past its share."""

from datetime import UTC, date, datetime

import pytest
from tests.briefing_helpers import user_clock

from app.models.brief_candidate_models import BriefCandidate, CandidateOrigin
from app.services.briefing.composition.spread import owed_for_spread, spread_problems
from app.services.briefing.fact_pool.pool import FactPool, PoolContext

_CONTEXT = PoolContext(
    reader="Ada",
    clock=user_clock("Asia/Kolkata", date(2026, 11, 11)),
    calendar=0,
    calendar_span="today",
    done_since=datetime(2026, 11, 10, tzinfo=UTC),
    recent_openings=[],
)


def _ask(title: str, source: str, app: str, **fields: object) -> BriefCandidate:
    return BriefCandidate.model_validate(
        {
            "origin": CandidateOrigin.APP_SIGNAL,
            "source": source,
            "app": app,
            "state": "you",
            "title": title,
            **fields,
        }
    )


def _pool(*candidates: BriefCandidate) -> FactPool:
    return FactPool(
        items=dict(enumerate(candidates, start=1)),
        series=[],
        quotes=[],
        goals=[],
        context=_CONTEXT,
        criteria={},
    )


THREE_APPS = _pool(
    *(_ask(f"Issue {n}", "linear", "Linear") for n in range(1, 6)),
    _ask("Prod alert", "slack", "Slack"),
    _ask("Spec comment", "notion", "Notion"),
)


def test_it_names_each_app_left_out_and_each_past_its_share() -> None:
    assert spread_problems([1, 2, 3, 4, 5, 6], THREE_APPS) == [
        "Notion has items waiting on the user and the brief places none of them; place at "
        "least one",
        "Linear holds 5 of the placed items, more than its share of 2, while other apps' "
        "asks go unsaid; place theirs instead of more of Linear's",
    ]


def test_repair_owes_the_first_ask_of_each_app_left_out() -> None:
    assert owed_for_spread([1, 2], THREE_APPS) == [6, 7]


@pytest.mark.parametrize(
    "third",
    [
        _ask("Board deck", "gaia", "GAIA"),
        _ask("Spec shipped", "notion", "Notion", state="lookback"),
        _ask("Spec comment", "notion", "Notion", seen_before=True),
    ],
    ids=["gaias_own_ask", "not_an_ask", "not_news"],
)
def test_only_an_apps_news_that_asks_the_user_counts_it_as_waiting(
    third: BriefCandidate,
) -> None:
    pool = _pool(_ask("Issue 1", "linear", "Linear"), _ask("Prod alert", "slack", "Slack"), third)

    assert spread_problems([1], pool) == []


def test_an_app_holding_just_its_share_is_not_over_it() -> None:
    pool = _pool(
        _ask("Issue 1", "linear", "Linear"),
        _ask("Issue 2", "linear", "Linear"),
        _ask("Alert 1", "slack", "Slack"),
        _ask("Alert 2", "slack", "Slack"),
        _ask("Spec comment", "notion", "Notion"),
    )

    assert spread_problems([1, 2, 3, 4], pool) == [
        "Notion has items waiting on the user and the brief places none of them; place at "
        "least one",
    ]
