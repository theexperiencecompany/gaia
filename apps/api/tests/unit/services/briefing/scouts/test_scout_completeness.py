"""A call's replay is complete only when nothing could have cut it short; only then is an unreturned row gone."""

import pytest

from app.constants.scouts import SCOUT_SIGNAL_CEILING
from app.models.playbook_models import ForEachStep, ToolStep
from app.models.scout_models import LearnQuestion, RecipeCall, SignalFields, SignalSource
from app.services.briefing.scouts.completeness import call_is_complete

_SOURCE = SignalSource(
    step_id="issues",
    kind="issue",
    items_path="nodes",
    fields=SignalFields(external_id="id", title="title"),
)


def _call(*steps: ToolStep | ForEachStep, source: SignalSource | None = _SOURCE) -> RecipeCall:
    return RecipeCall(
        question=LearnQuestion.NEEDS_ME, kind="issue", steps=list(steps), source=source
    )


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
    call = _call(ToolStep(id="issues", tool="LINEAR_LIST_ISSUES", args=args))

    assert call_is_complete(call, _values(returned), returned) is complete


def test_a_fanned_out_call_a_read_at_the_ceiling_or_an_unmapped_call_is_never_complete() -> None:
    fanned = _call(
        ToolStep(id="teams", tool="LINEAR_LIST_TEAMS"),
        ForEachStep(id="issues", tool="LINEAR_LIST_ISSUES", for_each="$steps.teams", max_items=5),
    )
    single = _call(ToolStep(id="issues", tool="LINEAR_LIST_ISSUES"))
    unmapped = _call(ToolStep(id="issues", tool="LINEAR_LIST_ISSUES"), source=None)

    assert call_is_complete(fanned, _values(3), 3) is False
    assert call_is_complete(single, _values(3), SCOUT_SIGNAL_CEILING) is False
    assert call_is_complete(single, _values(3), SCOUT_SIGNAL_CEILING - 1) is True
    assert call_is_complete(unmapped, _values(3), 3) is False


def test_an_account_record_is_one_whole_read() -> None:
    account = SignalSource(
        step_id="usage",
        kind="usage",
        account=True,
        fields=SignalFields(external_id="usage", title="usage"),
    )
    call = _call(ToolStep(id="usage", tool="get_usage", args={"limit": 1}), source=account)

    assert call_is_complete(call, {"usage": {"used": 3}}, 1) is True


def test_a_read_that_skipped_a_returned_row_is_never_complete() -> None:
    """#2317 review: a row the reader could not read went missing from memory and read as gone."""
    call = _call(ToolStep(id="issues", tool="LINEAR_LIST_ISSUES"))

    assert call_is_complete(call, _values(3), 2) is False
