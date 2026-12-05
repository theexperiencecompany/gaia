"""The catalog retrieval eval: its labels name real triggers, and its metrics score what they claim."""

import pytest
from scripts.evals.catalog_retrieval import (
    Corpus,
    Kind,
    Outcome,
    QueryCase,
    Scored,
    hit_rate,
    load_cases,
    mrr,
    validate_labels,
)

from app.config.oauth_config import all_integrations


def _case(case_id: str = "q", expected: tuple[str, ...] = ("B",)) -> QueryCase:
    return QueryCase(
        id=case_id, kind=Kind.TOOL, namespace="gmail", query="q", expected=list(expected)
    )


def test_every_labelled_trigger_is_a_registered_trigger() -> None:
    registered = {
        trigger.slug
        for integration in all_integrations()
        for trigger in integration.associated_triggers or []
    }
    labelled = {key for case in load_cases() if case.kind is Kind.TRIGGER for key in case.expected}

    assert labelled
    assert labelled <= registered


def test_query_ids_are_unique() -> None:
    ids = [case.id for case in load_cases()]

    assert len(ids) == len(set(ids))


def test_rank_is_the_best_placed_expected_key() -> None:
    assert Outcome(["A", "B", "C"]).rank_of(["C", "B"]) == 2
    assert Outcome(["A"]).rank_of(["Z"]) is None


def test_hit_rate_counts_only_ranks_within_the_cutoff() -> None:
    first, second, miss = _case("1"), _case("2"), _case("3")
    outcomes = [
        (first, Outcome(["B", "A"])),
        (second, Outcome(["A", "B"])),
        (miss, Outcome(["A", "C"])),
    ]

    assert hit_rate(outcomes, 1) == pytest.approx(1 / 3)
    assert hit_rate(outcomes, 2) == pytest.approx(2 / 3)


def test_mrr_averages_reciprocal_ranks_and_counts_a_miss_as_zero() -> None:
    outcomes = [
        (_case("1"), Outcome(["B"])),
        (_case("2"), Outcome(["A", "B"])),
        (_case("3"), Outcome(["A"])),
    ]

    assert mrr(outcomes) == pytest.approx((1 + 0.5 + 0) / 3)


def test_overlap_is_the_share_of_the_top_k_both_arms_returned() -> None:
    scored = Scored(_case(), Outcome(["A", "B", "C", "D"]), Outcome(["B", "A", "X", "Y"]), 4)

    assert scored.overlap == 0.5


def test_a_label_missing_from_the_corpus_fails_naming_the_query() -> None:
    corpora: dict[tuple[Kind, str], Corpus] = {(Kind.TOOL, "gmail"): {"A": {"description": "a"}}}

    with pytest.raises(SystemExit, match="q: B not in tool/gmail"):
        validate_labels([_case()], corpora)
