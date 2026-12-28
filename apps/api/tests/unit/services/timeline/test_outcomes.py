"""The words a piece of work ends with, and what an entry keeps of them."""

from app.constants.timeline import Result, Why
from app.models.timeline_models import Outcome, nothing, unconfirmed


def test_each_way_to_end_carries_what_it_was_given() -> None:
    assert nothing(Why.NO_MATCH, matched=0) == Outcome(
        Result.NOTHING, Why.NO_MATCH, about={"matched": 0}
    )
    assert unconfirmed(Why.LOST, "no word") == Outcome(
        Result.UNCONFIRMED, Why.LOST, message="no word"
    )


def test_an_entry_keeps_what_there_is_and_cuts_a_long_error() -> None:
    assert Outcome(Result.DONE).details == {}
    whole = Outcome(Result.FAILED, about={"n": 1}, code="E1", message="x" * 501)
    assert whole.details == {"about": {"n": 1}, "code": "E1", "message": "x" * 500}
