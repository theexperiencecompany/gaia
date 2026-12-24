"""The model's answer read as the picks code builds from."""

import pytest

from app.models.playbook_models import AskSlot, PickStep
from app.services.workflow.playbook.answer import LearnedPlaybook
from app.services.workflow.playbook.record import PlaybookPick, TimeValue


def _steps(*steps: dict[str, object]) -> list[PlaybookPick | PickStep]:
    answer = LearnedPlaybook.model_validate(
        {"is_worth_it": True, "why": "", "description": "d", "steps": list(steps)}
    )
    return [step.to_step() for step in answer.steps]


def _call(**fields: object) -> dict[str, object]:
    empty = {"id": "", "vary": [], "when": None, "for_each": None, "max_items": None}
    return {"call": "run1.A#1", **empty, **fields}


def test_a_call_is_taken_with_what_varies_when_and_for_what() -> None:
    [pick] = _steps(
        _call(
            id="a",
            vary=[
                {"arg": "since", "value": {"time": "$today", "format": None}},
                {"arg": "until", "value": {"time": "$now", "format": "%d.%m."}},
                {"arg": "text", "value": {"ask": "a line"}},
                {"arg": "to.0", "value": "$user.email"},
            ],
            when={"ask": "Is there any?"},
            for_each="$steps.b.items",
            max_items=4,
        )
    )
    assert isinstance(pick, PlaybookPick)
    assert pick.vary == {
        "since": TimeValue(placeholder="$today", format=None),
        "until": TimeValue(placeholder="$now", format="%d.%m."),
        "text": AskSlot.model_validate({"$ask": "a line"}),
        "to.0": "$user.email",
    }
    assert pick.when == AskSlot.model_validate({"$ask": "Is there any?"})
    assert (pick.for_each, pick.max_items) == ("$steps.b.items", 4)


@pytest.mark.parametrize("nothing", [None, ""])
def test_a_call_made_once_takes_no_number_of_items(nothing: str | None) -> None:
    [pick] = _steps(_call(for_each=nothing, when=nothing, max_items=9))
    assert isinstance(pick, PlaybookPick)
    assert (pick.for_each, pick.when, pick.max_items) == (None, None, None)


@pytest.mark.parametrize(
    ("written", "read"),
    [
        ("after:{{$today - 1d}} is:unread", "after:$today - 1d is:unread"),
        ("{$steps.a.id}", "$steps.a.id"),
        ("{ $item.id } of {$item.name}", "$item.id of $item.name"),
        ('{"a": "b"} costs $5', '{"a": "b"} costs $5'),
    ],
)
def test_a_placeholder_written_in_braces_is_read_without_them(written: str, read: str) -> None:
    [pick] = _steps(_call(vary=[{"arg": "query", "value": written}], when="{{$steps.a.id}}"))
    assert isinstance(pick, PlaybookPick)
    assert (pick.vary, pick.when) == ({"query": read}, "$steps.a.id")


def test_a_choice_keeps_its_question_and_what_it_is_made_from() -> None:
    [pick] = _steps({"id": "team", "pick": "Which team?", "options": ["Web", "Phone"]})
    assert isinstance(pick, PickStep)
    assert (pick.id, pick.pick.prompt, pick.options) == ("team", "Which team?", ["Web", "Phone"])
