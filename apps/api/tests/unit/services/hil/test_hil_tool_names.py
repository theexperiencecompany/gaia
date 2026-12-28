"""Whether a reviewed app's tool asks first when nobody listed it, read from its name.

test_composio_custom_tool_contract.py holds the rules to every tool of every app.
"""

import re

import pytest

from app.constants.hil_tool_names import (
    NameRule,
    _asks,
    _safe,
    _safe_change,
    asks_by_name,
    name_rule,
)
from app.models.oauth_models import OAuthIntegration
from app.services.hil.classification import curated_flag

pytestmark = pytest.mark.unit


@pytest.mark.regression
@pytest.mark.parametrize(
    "tool",
    [
        "GITHUB_CREATE_AN_ISSUE_COMMENT",
        "GITHUB_CREATE_A_REVIEW_FOR_A_PULL_REQUEST",
        "GITHUB_SUBMIT_A_REVIEW_FOR_A_PULL_REQUEST",
        "GITHUB_CREATE_OR_UPDATE_A_REPOSITORY_SECRET",
        "GITHUB_SET_GITHUB_ACTIONS_PERMISSIONS_FOR_A_REPOSITORY",
        "GITHUB_DELETE_A_MILESTONE",
        "JIRA_ADD_COMMENT",
        "NOTION_CREATE_COMMENT",
        "LINEAR_CREATE_LINEAR_COMMENT",
        "ASANA_CREATE_TASK_COMMENT",
        "DROPBOX_CREATE_FILE_REQUEST",
        "GMAIL_CREATE_FILTER",
        "SLACK_SET_THE_TOPIC_OF_A_CONVERSATION",
        "ZOOM_CREATE_A_MEETING",
    ],
)
def test_an_unlisted_write_that_others_see_or_that_cannot_be_undone_asks(tool: str) -> None:
    assert curated_flag(tool) is True


@pytest.mark.parametrize(
    "tool",
    [
        "GMAIL_CREATE_EMAIL_DRAFT",
        "GMAIL_CREATE_LABEL",
        "GMAIL_ADD_LABEL_TO_EMAIL",
        "GMAIL_FETCH_EMAILS",
        "OUTLOOK_CREATE_FORWARD_DRAFT",
        "OUTLOOK_MOVE_MESSAGE",
        "OUTLOOK_DELETE_MESSAGE",
        "GITHUB_ADD_LABELS_TO_AN_ISSUE",
        "GITHUB_MARK_NOTIFICATIONS_AS_READ",
        "GITHUB_CREATE_REACTION_FOR_AN_ISSUE_COMMENT",
        "GITHUB_LIST_REPOSITORY_SECRETS",
        "SLACK_ADD_REACTION_TO_AN_ITEM",
        "SLACK_SET_STATUS",
        "NOTION_UPDATE_PAGE",
        "NOTION_DELETE_BLOCK",
        "NOTION_SEND_FILE_UPLOAD",
        "GOOGLEDOCS_INSERT_TEXT_ACTION",
        "GOOGLEDRIVE_TRASH_FILE",
        "TODOIST_UPDATE_TASK2",
        "TRELLO_UPDATE_CARDS_DUE_BY_ID_CARD",
        "HUBSPOT_UPDATE_DEAL",
    ],
)
def test_a_read_or_a_private_change_stays_unasked(tool: str) -> None:
    assert curated_flag(tool) is False


def test_a_write_no_rule_knows_asks() -> None:
    assert name_rule("NOTION", "NOTION_LAUNCH_ROCKET") is None
    assert asks_by_name("NOTION", "NOTION_LAUNCH_ROCKET") is True
    # A known verb is not enough: the kind of thing has to be known too.
    assert asks_by_name("NOTION", "NOTION_CREATE_ROCKET") is True


def test_a_rule_of_one_app_says_nothing_about_another() -> None:
    assert asks_by_name("NOTION", "NOTION_DELETE_BLOCK") is False
    assert asks_by_name("TRELLO", "TRELLO_DELETE_BLOCK") is True


@pytest.mark.parametrize("toolkit", ["notion", "NOTION"])
def test_a_toolkit_is_the_same_in_either_case(toolkit: str) -> None:
    assert asks_by_name(toolkit, "NOTION_DELETE_BLOCK") is False


def test_a_custom_tool_is_read_without_its_mark_unless_it_is_a_declared_read() -> None:
    assert asks_by_name("GMAIL", "GMAIL_CUSTOM_CREATE_LABEL") is False
    assert name_rule("GMAIL", "GMAIL_CUSTOM_GATHER_CONTEXT") is None
    assert asks_by_name("GMAIL", "GMAIL_CUSTOM_GATHER_CONTEXT") is False


def test_a_rule_keeps_its_reason_its_words_its_answer_and_its_apps() -> None:
    words = re.compile("_ROCKET_")
    apps = frozenset({"NOTION", "TRELLO"})
    assert _safe("Why.", "_ROCKET_", "NOTION", "TRELLO") == NameRule("Why.", words, False, apps)
    assert _asks("Why.", "_ROCKET_", "NOTION", "TRELLO") == NameRule("Why.", words, True, apps)


def test_a_safe_change_is_a_known_verb_on_a_known_kind_of_thing() -> None:
    rule = _safe_change("Why.", "ROCKET|PROBE", "NOTION")
    assert (rule.why, rule.asks, rule.apps) == ("Why.", False, frozenset({"NOTION"}))
    names = ["_CREATE_ROCKET_", "_UPDATE_A_PROBE_", "_DELETE_ROCKET_", "_CREATE_ROCKETS_"]
    assert [bool(rule.names.search(name)) for name in names] == [True, True, False, False]


def _reviewed(destructive_tools: list[str] | None) -> OAuthIntegration:
    return OAuthIntegration(
        id="notes",
        name="Notes",
        description="Notes.",
        category="productivity",
        provider="notes",
        managed_by="internal",
        destructive_tools=destructive_tools,
    )


def test_the_list_wins_over_a_rule_that_would_let_the_tool_through() -> None:
    assert _reviewed(["NOTES_CREATE_TASK"]).asks_first("NOTES_CREATE_TASK") is True
    assert _reviewed([]).asks_first("NOTES_CREATE_TASK") is False
    assert _reviewed([]).asks_first("NOTES_CREATE_ROCKET") is True


def test_an_app_nobody_reviewed_is_left_to_the_classifier() -> None:
    assert _reviewed(None).asks_first("NOTES_CREATE_TASK") is None
