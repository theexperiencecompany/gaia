"""HIL vocabularies that must cover a whole enum: decisions onto outcomes, ask reasons onto card lines."""

from typing import get_args

from app.constants.hil import ASK_SENTENCES, DECISION_OUTCOME, ApprovalDecision
from shared.py.analytics.catalog.hil import ApprovalDecided
from shared.py.approvals import DecidedOutcome, HilAskReason


def test_every_user_decision_maps_onto_a_distinct_decided_outcome() -> None:
    assert set(DECISION_OUTCOME) == set(get_args(ApprovalDecision))
    assert sorted(DECISION_OUTCOME.values()) == sorted(get_args(DecidedOutcome))


def test_the_approval_decided_event_takes_exactly_the_decided_outcomes() -> None:
    annotation = ApprovalDecided.model_fields["outcome"].annotation
    assert set(get_args(annotation)) == {DecidedOutcome, type(None)}


def test_every_ask_reason_says_what_its_card_shows() -> None:
    assert set(ASK_SENTENCES) == set(HilAskReason)
