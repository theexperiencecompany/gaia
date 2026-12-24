"""What the model reads about an app's event before it listens for it."""

import json
from unittest.mock import patch

from pydantic import BaseModel
import pytest

from app.agents.tools import trigger_fields
from app.agents.tools.trigger_fields import HOW_TO_WRITE_AN_EVENT, render_catalog
from app.models.trigger_subscription_models import (
    MatchableField,
    MatchableFieldType,
    MatchableTrigger,
)
from app.services.triggers.scope_catalog import ScopeField

pytestmark = pytest.mark.unit

OPERATORS = (
    "Operators by type: string -> contains, ends_with, equals, not_contains, not_equals, "
    "starts_with; integer -> equals, greater_or_equal, greater_than, less_or_equal, less_than, "
    "not_equals; number -> equals, greater_or_equal, greater_than, less_or_equal, less_than, "
    "not_equals; string_list -> contains, not_contains; boolean -> equals, not_equals"
)


class _PullRequest(BaseModel):
    title: str
    number: int
    labels: list[dict[str, str]]
    body: str


class _Title(BaseModel):
    title: str


#: The event is written as its start, under its own name.
HOW_TO_WRITE = HOW_TO_WRITE_AN_EVENT.format(name="pr").split("\n")
TITLE = MatchableField(
    name="title", type=MatchableFieldType.STRING, description="Its title", example="Fix login"
)
NUMBER = MatchableField(
    name="number", type=MatchableFieldType.INTEGER, description="Its number", example="12"
)


def _printed(entry: MatchableTrigger, *scope: ScopeField) -> str:
    with (
        patch.object(trigger_fields, "get_matchable_trigger", {"pr": entry}.get),
        patch.object(trigger_fields, "scope_fields_for", {"pr": scope}.__getitem__),
    ):
        return render_catalog("pr")


def test_an_event_is_read_with_its_fields_what_it_is_about_and_what_cannot_be_matched() -> None:
    entry = MatchableTrigger(
        payload_model=_PullRequest,
        fields=(TITLE, NUMBER),
        excluded={"labels": "a list of objects", "body": "too long"},
    )

    assert _printed(
        entry,
        ScopeField("repos", "list of text", "Repositories", required=True),
        ScopeField("branch", "text", "Only this branch", required=False),
    ).split("\n") == [
        "Matchable fields for pr:",
        "  title (string): Its title. Example: Fix login",
        "  number (integer): Its number. Example: 12",
        "Say which one it is about, in scope:",
        "  repos (list of text, required): Repositories",
        "  branch (text): Only this branch",
        "Not matchable:",
        "  body: too long",
        "  labels: a list of objects",
        OPERATORS,
        *HOW_TO_WRITE,
    ]


def test_what_an_event_does_not_have_is_not_mentioned() -> None:
    entry = MatchableTrigger(payload_model=_Title, fields=(TITLE,))

    assert _printed(entry).split("\n") == [
        "Matchable fields for pr:",
        "  title (string): Its title. Example: Fix login",
        OPERATORS,
        *HOW_TO_WRITE,
    ]


def test_an_unknown_event_is_answered_with_the_ones_there_are() -> None:
    with patch.object(trigger_fields, "MATCHABLE_TRIGGERS", {"pr": 1, "mail": 2}):
        said = render_catalog("moon_landing")

    assert said == "'moon_landing' is not an event GAIA can listen for. Events: mail, pr"


def test_the_example_to_copy_names_the_event_and_reads_as_json() -> None:
    example = HOW_TO_WRITE[1].strip()

    assert json.loads(example) == {
        "name": "pr",
        "conditions": [{"field_name": "...", "operator": "...", "value": "..."}],
    }
