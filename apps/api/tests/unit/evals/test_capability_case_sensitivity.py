"""An expectation the agent met must not silently become unpassable.

A projection that lowercases only what it read and compares it with the raw YAML term can never
match an expectation carrying an uppercase letter. The run then looks like an agent failure.
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from scripts.evals.core.types import Case
from scripts.evals.suites.capability import _compute_end_state, _named

from app.constants.tasks import Priority, TaskAssignee, TaskDocumentKind
from app.models.task_models import ChecklistItem, TaskNote
from app.schemas.tasks import TaskDetailResponse, TaskResponse
from app.services.tasks import reading

NOW = datetime(2027, 1, 1, tzinfo=UTC)


def _titled(title: str) -> TaskResponse:
    return TaskResponse.model_construct(title=title)


def _case(end_state: dict[str, object]) -> Case:
    return Case(id="c", ticket="t", prompt="p", expected={"end_state": end_state})


def test_mixed_case_title_matches_the_stored_document() -> None:
    """The exact bug: the agent stored "Sam's birthday" and the gate said no."""
    docs = [_titled("Sam's birthday")]
    match = _named(docs, {"title": "Sam's birthday"})
    assert match == docs, "an exactly-correct title failed to match because of its capital S"
    assert _named(docs, {"title_contains": "SAM"}) == docs


def test_mixed_case_title_still_rejects_a_different_document() -> None:
    """Mutation guard: normalizing case must not make every title match."""
    docs = [_titled("Alex's birthday")]
    match = _named(docs, {"title": "Sam's birthday"})
    assert match == [], "case normalization turned the title check into a pass-everything gate"


def test_title_match_ignores_surrounding_whitespace_on_both_sides() -> None:
    docs = [_titled("  book the London flight  ")]
    match = _named(docs, {"title": "book the London flight"})
    assert match == docs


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


def _task(title: str, **said: object) -> TaskDetailResponse:
    """Build a task as the page shows it; said is what the test is about."""
    shown = {
        "id": title,
        "title": title,
        "body": None,
        "notes": [],
        "checklist": [],
        "triggers": [],
        "is_reminder": False,
        "completed_at": None,
        "assignee": TaskAssignee.USER,
        "priority": Priority.NONE,
        "due_on": None,
        "due_at": None,
        "due_time": None,
    }
    return TaskDetailResponse.model_construct(None, **{**shown, **said})


async def _seen(tasks: list[TaskDetailResponse], end_state: dict[str, object]) -> dict[str, object]:
    async def _get(_user_id: str, task_id: str) -> TaskDetailResponse:
        return next(task for task in tasks if task.id == task_id)

    page = AsyncMock(return_value=SimpleNamespace(tasks=tasks))
    with patch.object(reading, "list_tasks", page), patch.object(reading, "get_task", _get):
        return await _compute_end_state(_case(end_state), "user-1", "")


async def test_of_two_titles_with_the_words_the_one_that_fits_the_rest_is_read() -> None:
    """Regression: a right 14:00 reminder failed because "Wrap up the site visit" was found first."""
    tasks = [
        _task("Wrap up the site visit", is_reminder=True, due_time=time(15, 20)),
        _task("Site visit", is_reminder=True, due_time=time(14)),
    ]
    want: dict[str, object] = {
        "reminders": [
            {"title_contains": "site visit", "datetime_contains": "14:00"},
            {"title_contains": "wrap", "datetime_contains": "15:20"},
        ]
    }
    assert await _seen(tasks, want) == want
    assert await _seen(tasks[:1], want) != want


@pytest.mark.parametrize(
    "said",
    [
        {"body": "Room B14-Ost, 40 slides at most"},
        {"checklist": [ChecklistItem(id="1", title="Go to B14-Ost")]},
        {
            "assignee": TaskAssignee.GAIA,
            "notes": [TaskNote(kind=TaskDocumentKind.CANVAS, body="B14-Ost", updated_at=NOW)],
        },
    ],
    ids=["details", "checklist", "canvas"],
)
async def test_a_fact_counts_wherever_the_task_holds_it(said: dict[str, object]) -> None:
    want: dict[str, object] = {"tasks": [{"title_contains": "thesis", "says": "B14-Ost"}]}
    assert await _seen([_task("Thesis defence", **said)], want) == want


@pytest.mark.parametrize(
    "task",
    [
        _task("Thesis defence", body="Room to be told"),
        _task("Thesis defence", body="B14-Ost", is_reminder=True),
        _task("Thesis defence", body="B14-Ost", completed_at=NOW),
    ],
    ids=["without it", "a reminder", "finished"],
)
async def test_an_open_task_that_holds_the_fact_is_still_needed(task: TaskDetailResponse) -> None:
    want: dict[str, object] = {"tasks": [{"title_contains": "thesis", "says": "B14-Ost"}]}
    assert await _seen([task], want) != want


@pytest.mark.parametrize(("days_away", "is_right"), [(30, True), (364, False), (-1, False)])
async def test_a_reminder_set_a_year_late_is_not_the_one_asked_for(
    days_away: int, is_right: bool
) -> None:
    """Asked on the 24th for "the 22nd", GAIA saved the 22nd of next year and the case passed."""
    due = datetime.now(UTC) + timedelta(days=days_away)
    task = _task("Blood test", is_reminder=True, due_at=due)
    want: dict[str, object] = {"reminders": [{"title_contains": "blood", "within_days": 31}]}
    assert (await _seen([task], want) == want) is is_right
