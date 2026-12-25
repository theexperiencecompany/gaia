"""What the user is told of a task that can't go on until they put something right."""

from datetime import UTC, datetime, timedelta

import pytest

from app.constants.tasks import AskGroup, TaskNeed
from app.models.task_models import TaskApp, TaskDocument, TaskTriggerDocument
from app.services.tasks.asks import shown_fix

pytestmark = pytest.mark.unit

NOW = datetime(2027, 1, 4, 12, tzinfo=UTC)
TASK = TaskDocument.model_validate(
    {"id": "t", "user_id": "u", "title": "Camera", "assignee": "gaia"}
)


def _watch(label: str, **blind: object) -> TaskTriggerDocument:
    watch = {
        "sentence": "Tell me",
        "template": "state",
        "source": {"rung": "page", "label": label},
        "condition": {},
        "every_minutes": 60,
        **blind,
    }
    return TaskTriggerDocument.model_validate(
        {
            "id": label,
            "user_id": "u",
            "task_id": "t",
            "kind": "watch",
            "set_by": "user",
            "watch": watch,
        }
    )


def _blind(label: str, hours: int, why: str | None = None) -> TaskTriggerDocument:
    since = NOW - timedelta(hours=hours)
    return _watch(label, blind_reason="blocked", blind_since=since, blind_why=why)


@pytest.mark.parametrize(
    ("triggers", "happened"),
    [
        (
            [_blind("Camera House", 5, "the shop turns GAIA away.")],
            "GAIA can't see Camera House: the shop turns GAIA away.",
        ),
        ([_blind("Camera House", 5)], "GAIA can't see Camera House right now."),
        (
            [_watch("Photo Hut"), _blind("Lens World", 2), _blind("Camera House", 5)],
            "GAIA can't see Camera House right now.",
        ),
    ],
    ids=["with why", "why unknown", "the longest of several"],
)
def test_a_watch_out_of_sight_says_what_and_why(
    triggers: list[TaskTriggerDocument], happened: str
) -> None:
    ask = shown_fix(TASK, TaskNeed.BLIND, [], triggers)
    assert (ask.group, ask.happened, ask.prompt) == (
        AskGroup.FIX,
        happened,
        "Look somewhere else?",
    )


def test_an_app_that_signed_gaia_out_is_named_and_can_be_signed_in_to() -> None:
    apps = [
        TaskApp(integration_id="gmail", name="Gmail", is_connected=True, is_expired=False),
        TaskApp(integration_id="notion", name="Notion", is_connected=False, is_expired=False),
        TaskApp(integration_id="slack", name="Slack", is_connected=False, is_expired=True),
    ]
    ask = shown_fix(TASK, TaskNeed.RECONNECT, apps, [])
    assert (ask.happened, ask.prompt, ask.connects) == (
        "GAIA was signed out of Slack.",
        "Sign in to Slack again?",
        "slack",
    )
