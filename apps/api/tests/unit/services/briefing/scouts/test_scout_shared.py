"""A learned watch is shared only when its calls carry nothing read from the learner's own data."""

import pytest

from app.models.playbook_models import ToolStep
from app.services.briefing.scouts.shared import LearnCall, is_shared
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

    assert is_shared(steps, [_TEAMS], ADA, {}) is True


def test_a_call_naming_an_id_an_earlier_call_returned_is_the_learners_alone() -> None:
    steps = [ToolStep(id="team", tool="list_issues_by_team", args={"team_id": "team-7f3"})]

    assert is_shared(steps, [_TEAMS], ADA, {}) is False


def test_a_call_naming_the_learners_own_email_is_theirs_alone() -> None:
    steps = [ToolStep(id="mine", tool="search", args={"query": {"author": "Ada@Example.com"}})]

    assert is_shared(steps, [], ADA, {}) is False


def test_a_name_an_app_returned_outside_an_id_key_does_not_make_it_personal() -> None:
    steps = [ToolStep(id="core", tool="search", args={"label": "Core"})]

    assert is_shared(steps, [_TEAMS], ADA, {}) is True


@pytest.mark.parametrize("slot", [{"$ask": "Ada"}, {"$time": "Ada"}], ids=["ask", "time"])
def test_a_slots_own_text_is_never_read_as_the_learners_data(slot: dict[str, str]) -> None:
    steps = [ToolStep(id="mine", tool="search", args={"query": slot})]

    assert is_shared(steps, [], ADA, {}) is True


@pytest.mark.parametrize(
    "arg", [{"project": 4417}, {"projects": ["team-7f3"]}], ids=["number", "list_item"]
)
def test_a_returned_id_inside_a_number_or_a_list_arg_is_the_learners_alone(
    arg: dict[str, object],
) -> None:
    calls = [LearnCall(tool_name="list_projects", args={}, result={"data": [{"id": 4417}]}), _TEAMS]
    steps = [ToolStep(id="team", tool="list_issues", args=arg)]

    assert is_shared(steps, calls, ADA, {}) is False


def test_an_id_listed_under_an_id_key_is_one_the_app_returned() -> None:
    calls = [LearnCall(tool_name="get_team", args={}, result={"member_id": ["u-91", "u-92"]})]
    steps = [ToolStep(id="mine", tool="list_issues", args={"assignee": "u-92"})]

    assert is_shared(steps, calls, ADA, {}) is False


_SLACK_DMS = LearnCall(
    tool_name="SLACK_LIST_CONVERSATIONS",
    args={"types": "im"},
    result={"channels": [{"id": "D04ABC123XY", "user": "U05ZZZ999QQ"}]},
)
_SLACK_USERS = LearnCall(
    tool_name="SLACK_LIST_ALL_USERS",
    args={},
    result={"members": [{"id": "U05ZZZ999QQ", "real_name": "Benjamin Ortiz"}]},
)


def _slack_steps(step_id: str = "dms", channel: object = "$item.id") -> list[ToolStep]:
    return [
        ToolStep(id="list", tool="SLACK_LIST_CONVERSATIONS", args={"types": "im"}),
        ToolStep(id=step_id, tool="SLACK_FETCH_CONVERSATION_HISTORY", args={"channel": channel}),
    ]


def test_a_recipe_resolving_its_ids_from_earlier_steps_is_shared() -> None:
    steps = _slack_steps(channel="$steps.list.channels.0.id")

    assert is_shared(steps, [_SLACK_DMS, _SLACK_USERS], ADA, {}) is True


@pytest.mark.parametrize(
    "literal",
    [
        "D04ABC123XY",
        "C0123ABCD",
        "7c9e6679-7425-40de-944b-e07fc1f90ae7",
        "507f1f77bcf86cd799439011",
    ],
    ids=["slack_dm", "slack_channel", "uuid", "object_id"],
)
def test_a_literal_that_looks_like_an_entity_id_is_the_learners_alone_even_if_no_call_returned_it(
    literal: str,
) -> None:
    assert is_shared(_slack_steps(channel=literal), [], ADA, {}) is False


def test_an_id_returned_in_a_result_that_came_back_as_text_is_the_learners_alone() -> None:
    text = LearnCall(
        tool_name="SLACK_LIST_CONVERSATIONS", args={}, result='{"channels": [{"id": "dm-ben"'
    )

    assert is_shared(_slack_steps(channel="dm-ben"), [text], ADA, {}) is False


def test_a_literal_in_a_longer_string_with_a_placeholder_is_still_checked() -> None:
    steps = _slack_steps(channel="D04ABC123XY:$item.ts")

    assert is_shared(steps, [], ADA, {}) is False


@pytest.mark.parametrize(
    "step_id", ["dm_benjamin", "ortiz", "D04ABC123XY"], ids=["first", "last", "id"]
)
def test_a_step_id_built_from_a_name_or_an_id_is_the_learners_alone(step_id: str) -> None:
    assert is_shared(_slack_steps(step_id=step_id), [_SLACK_DMS, _SLACK_USERS], ADA, {}) is False


def test_a_person_a_result_names_is_not_a_literal_of_a_shared_recipe() -> None:
    steps = [ToolStep(id="from", tool="search", args={"query": "Benjamin Ortiz"})]

    assert is_shared(steps, [_SLACK_USERS], ADA, {}) is False


def test_a_json_boolean_under_an_id_key_is_not_an_id() -> None:
    flag = LearnCall(tool_name="get_me", args={}, result={"id": True, "key": None})
    steps = [ToolStep(id="open", tool="search", args={"query": "true"})]

    assert is_shared(steps, [flag], ADA, {}) is True


@pytest.mark.parametrize(
    "arg", ["2026-12-14", "unread", "in:dm", 100], ids=["date", "word", "filter", "number"]
)
def test_dates_words_and_small_numbers_are_not_entity_ids(arg: object) -> None:
    steps = [ToolStep(id="recent", tool="search", args={"query": arg})]

    assert is_shared(steps, [], ADA, {}) is True


@pytest.mark.parametrize(
    "query",
    ["from:ada", "from:ada@example.com is:unread", "assignee:u-92 open", "to Ada Lovelace"],
    ids=["first_name", "email", "returned_short_id", "name_words"],
)
def test_a_query_that_mentions_the_learner_or_a_returned_id_is_the_learners_alone(
    query: str,
) -> None:
    calls = [LearnCall(tool_name="get_team", args={}, result={"member_id": ["u-92"]})]
    steps = [ToolStep(id="found", tool="search", args={"query": query})]

    assert is_shared(steps, calls, ADA, {}) is False


def test_a_word_that_only_contains_a_personal_value_is_still_shared() -> None:
    steps = [ToolStep(id="found", tool="search", args={"query": "adaptive roadmap"})]

    assert is_shared(steps, [], ADA, {}) is True


def test_a_query_naming_the_learners_email_handle_is_theirs_alone() -> None:
    learner = PlaybookUser(email="grace.h@example.com", name="Zed", timezone="UTC")
    steps = [ToolStep(id="found", tool="search", args={"query": "from:grace.h"})]

    assert is_shared(steps, [], learner, {}) is False


def test_a_call_naming_the_users_handle_on_the_app_is_theirs_alone() -> None:
    """Dec 18: a Twitter recipe shared from another user carried their handle into the founder's brief."""
    steps = [ToolStep(id="mentions", tool="recent_search", args={"query": "@dhruvm -is:retweet"})]

    assert is_shared(steps, [], ADA, {"username": "DhruvM"}) is False


def test_account_and_moment_placeholders_are_anyones() -> None:
    steps = [
        ToolStep(
            id="mentions",
            tool="recent_search",
            args={"query": "@$account.handle -from:$account.handle", "start": "$since_unix"},
        )
    ]

    assert is_shared(steps, [], ADA, {"username": "dhruvm"}) is True


def test_a_call_naming_the_local_part_of_the_users_app_email_is_theirs_alone() -> None:
    steps = [ToolStep(id="mine", tool="search", args={"query": "to:ada.l"})]

    assert is_shared(steps, [], ADA, {"email": "ada.l@work.io"}) is False
