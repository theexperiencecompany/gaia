"""An expected value with a capital letter must not silently become unpassable.

A projection that lowercases only what it read and compares it with the raw YAML term can never
match an expectation carrying an uppercase letter. The run then looks like an agent failure.
"""

from __future__ import annotations

from scripts.evals.core.types import Case
from scripts.evals.suites.capability import _compute_end_state, _named

from app.schemas.tasks import TaskResponse


def _titled(title: str) -> TaskResponse:
    return TaskResponse.model_construct(title=title)


def _case(end_state: dict[str, object]) -> Case:
    return Case(id="c", ticket="t", prompt="p", expected={"end_state": end_state})


def test_mixed_case_title_matches_the_stored_document() -> None:
    """The exact bug: the agent stored "Sam's birthday" and the gate said no."""
    docs = [_titled("Sam's birthday")]
    match = _named(docs, {"title": "Sam's birthday"})
    assert match is not None, "an exactly-correct title failed to match because of its capital S"
    assert _named(docs, {"title_contains": "SAM"}) is match


def test_mixed_case_title_still_rejects_a_different_document() -> None:
    """Mutation guard: normalizing case must not make every title match."""
    docs = [_titled("Alex's birthday")]
    match = _named(docs, {"title": "Sam's birthday"})
    assert match is None, "case normalization turned the title check into a pass-everything gate"


def test_title_match_ignores_surrounding_whitespace_on_both_sides() -> None:
    docs = [_titled("  book the London flight  ")]
    match = _named(docs, {"title": "book the London flight"})
    assert match is not None


async def test_answer_contains_is_case_insensitive() -> None:
    """A capitalized fact must be findable in the agent's prose."""
    projected = await _compute_end_state(
        _case({"answer_contains": "Lisbon"}), "user-1", "The capital of Portugal is Lisbon."
    )
    assert projected["answer_contains"] == "Lisbon", (
        "a correct answer failed because the expectation was capitalized"
    )


async def test_answer_contains_still_fails_when_the_fact_is_absent() -> None:
    """Mutation guard: the gate must still be able to fail."""
    projected = await _compute_end_state(
        _case({"answer_contains": "Lisbon"}), "user-1", "The capital of Portugal is Madrid."
    )
    assert projected["answer_contains"] == ""
