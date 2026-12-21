"""A replay is complete only when nothing could have cut it short; only then is an unreturned row gone."""

import pytest

from app.constants.scouts import SCOUT_SIGNAL_CEILING
from app.models.playbook_models import ForEachStep, PlaybookBody, ToolStep
from app.models.scout_models import SignalFields, SignalSource
from app.services.briefing.scouts.completeness import read_is_complete

_SOURCE = SignalSource(
    step_id="issues",
    kind="issue",
    items_path="nodes",
    fields=SignalFields(external_id="$.id", title="$.title"),
)


def _playbook(*steps: ToolStep | ForEachStep) -> PlaybookBody:
    return PlaybookBody(description="Linear issues", steps=list(steps))


def _values(n: int) -> dict[str, object]:
    return {"issues": {"nodes": [{"id": str(i), "title": f"Issue {i}"} for i in range(n)]}}


@pytest.mark.parametrize(
    ("args", "returned", "complete"),
    [
        ({"first": 20}, 12, True),
        ({"first": 20}, 20, False),
        ({"limit": 10}, 11, False),
        ({"assignee": "me"}, 12, True),
        ({"per_page": True}, 12, True),
        ({"limit": "20"}, 20, False),
        ({"limit": "20"}, 12, True),
        ({"limit": "$steps.config.page_size"}, 10, False),
    ],
    ids=[
        "under-a-page",
        "a-full-page",
        "over-a-page",
        "no-page-size",
        "a-flag-is-no-size",
        "a-full-page-written-as-text",
        "under-a-page-written-as-text",
        "a-size-only-the-replay-knows",
    ],
)
def test_a_read_is_complete_only_when_no_page_it_asked_for_came_back_full(
    args: dict[str, object], returned: int, complete: bool
) -> None:
    playbook = _playbook(ToolStep(id="issues", tool="LINEAR_LIST_ISSUES", args=args))

    assert read_is_complete(playbook, [_SOURCE], _values(returned), returned) is complete


def test_a_repeated_call_or_a_read_at_the_ceiling_or_a_missing_step_is_never_complete() -> None:
    repeated = _playbook(
        ToolStep(id="teams", tool="LINEAR_LIST_TEAMS"),
        ForEachStep(id="issues", tool="LINEAR_LIST_ISSUES", for_each="$steps.teams", max_items=5),
    )
    single = _playbook(ToolStep(id="issues", tool="LINEAR_LIST_ISSUES"))
    other = _playbook(ToolStep(id="projects", tool="LINEAR_LIST_PROJECTS"))

    assert read_is_complete(repeated, [_SOURCE], _values(3), 3) is False
    assert read_is_complete(single, [_SOURCE], _values(3), SCOUT_SIGNAL_CEILING) is False
    assert read_is_complete(single, [_SOURCE], _values(3), SCOUT_SIGNAL_CEILING - 1) is True
    assert read_is_complete(other, [_SOURCE], {"projects": []}, 0) is False


def test_a_read_that_skipped_a_returned_row_is_never_complete() -> None:
    """#2317 review: a row the reader could not read went missing from memory and read as gone."""
    playbook = _playbook(ToolStep(id="issues", tool="LINEAR_LIST_ISSUES"))

    assert read_is_complete(playbook, [_SOURCE], _values(3), 2) is False
