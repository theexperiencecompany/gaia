"""The apps a task's run opens holding."""

from datetime import UTC, datetime

import pytest

from app.constants.tasks import TaskAssignee, TriggerKind, TriggerSetter
from app.models.external_ref_models import ExternalRefSource
from app.models.task_models import TaskDocument, TaskTriggerDocument
from app.services.tasks.engine.agent import _apps_of
from tests.factories import stable_object_id

pytestmark = pytest.mark.unit

ME = stable_object_id("me")


def _task(about: ExternalRefSource | None) -> TaskDocument:
    return TaskDocument(
        id=stable_object_id("task"),
        user_id=ME,
        title="Chase the rent",
        assignee=TaskAssignee.GAIA,
        external_ref_source=about,
        external_ref_id=None if about is None else "t1",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def _event(name: str, app: str | None) -> TaskTriggerDocument:
    return TaskTriggerDocument(
        id=stable_object_id(name),
        user_id=ME,
        task_id=stable_object_id("task"),
        kind=TriggerKind.EVENT,
        set_by=TriggerSetter.USER,
        trigger_name=name,
        integration_id=app,
    )


CALENDAR = _event("calendar_event_created", "googlecalendar")
MAIL = _event("gmail_new_message", "gmail")


@pytest.mark.parametrize(
    ("about", "starts", "opens_with"),
    [
        (None, [], []),
        (ExternalRefSource.GMAIL_THREAD, [], ["gmail"]),
        (ExternalRefSource.INBOX_DESK, [], ["gmail"]),
        (ExternalRefSource.APP_LEARNER, [_event("integration_connected", None)], []),
        (None, [CALENDAR, MAIL], ["googlecalendar", "gmail"]),
        (ExternalRefSource.GMAIL_THREAD, [MAIL], ["gmail"]),
    ],
    ids=["nothing", "a mail thread", "the desk", "the app learner", "its events", "named once"],
)
def test_a_tasks_run_opens_with_the_apps_it_is_about(
    about: ExternalRefSource | None, starts: list[TaskTriggerDocument], opens_with: list[str]
) -> None:
    """Regression: 119 of 180 searches in prod runs only led to activating the task's own app."""
    assert _apps_of(_task(about), starts) == opens_with
