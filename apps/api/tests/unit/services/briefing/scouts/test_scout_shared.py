"""A learned watch is shared only when its calls carry nothing read from the learner's own data."""

import pytest

from app.models.playbook_models import ToolStep
from app.services.briefing.scouts.freeze import LearnCall
from app.services.briefing.scouts.shared import is_shared, is_shared_stored
from app.services.workflow.playbook.evaluator import PlaybookUser

ADA = PlaybookUser(email="ada@example.com", name="Ada", timezone="UTC")
_TEAMS = LearnCall(
    tool_name="list_teams", args={}, result={"data": [{"id": "team-7f3", "name": "Core"}]}
)


def test_calls_of_plain_words_and_placeholders_are_shared() -> None:
    steps = [
        ToolStep(id="mine", tool="list_issues", args={"assignee": "me", "state": "open"}),
        ToolStep(id="by", tool="search", args={"query": "$user.email", "limit": 5}),
    ]

    assert is_shared(steps, [_TEAMS], ADA) is True


def test_a_call_naming_an_id_an_earlier_call_returned_is_the_learners_alone() -> None:
    steps = [ToolStep(id="team", tool="list_issues_by_team", args={"team_id": "team-7f3"})]

    assert is_shared(steps, [_TEAMS], ADA) is False


def test_a_call_naming_the_learners_own_email_is_theirs_alone() -> None:
    steps = [ToolStep(id="mine", tool="search", args={"query": {"author": "Ada@Example.com"}})]

    assert is_shared(steps, [], ADA) is False


def test_a_name_an_app_returned_outside_an_id_key_does_not_make_it_personal() -> None:
    steps = [ToolStep(id="core", tool="search", args={"label": "Core"})]

    assert is_shared(steps, [_TEAMS], ADA) is True


def test_a_stored_watch_of_plain_words_and_counts_is_shared() -> None:
    steps = [ToolStep(id="mine", tool="list_issues", args={"assignee": "me", "first": 50})]

    assert is_shared_stored(steps, ADA) is True


def test_a_stored_watch_naming_a_literal_under_an_id_key_is_the_learners_alone() -> None:
    steps = [ToolStep(id="team", tool="list_issues_by_team", args={"teamId": "team-7f3"})]

    assert is_shared_stored(steps, ADA) is False


def test_a_stored_watch_naming_the_learners_own_name_is_theirs_alone() -> None:
    steps = [ToolStep(id="mine", tool="search", args={"query": "ada"})]

    assert is_shared_stored(steps, ADA) is False


@pytest.mark.parametrize("slot", [{"$ask": "Ada"}, {"$time": "Ada"}], ids=["ask", "time"])
def test_a_slots_own_text_is_never_read_as_the_learners_data(slot: dict[str, str]) -> None:
    steps = [ToolStep(id="mine", tool="search", args={"query": slot})]

    assert is_shared(steps, [], ADA) is True


@pytest.mark.parametrize(
    "arg", [{"project": 4417}, {"projects": ["team-7f3"]}], ids=["number", "list_item"]
)
def test_a_returned_id_inside_a_number_or_a_list_arg_is_the_learners_alone(
    arg: dict[str, object],
) -> None:
    calls = [LearnCall(tool_name="list_projects", args={}, result={"data": [{"id": 4417}]}), _TEAMS]
    steps = [ToolStep(id="team", tool="list_issues", args=arg)]

    assert is_shared(steps, calls, ADA) is False


def test_an_id_listed_under_an_id_key_is_one_the_app_returned() -> None:
    calls = [LearnCall(tool_name="get_team", args={}, result={"member_id": ["u-91", "u-92"]})]
    steps = [ToolStep(id="mine", tool="list_issues", args={"assignee": "u-92"})]

    assert is_shared(steps, calls, ADA) is False
