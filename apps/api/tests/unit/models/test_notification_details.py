"""A notification's details at the request boundary: every producer's shape validates, anything else is refused."""

from typing import get_args

from pydantic import TypeAdapter, ValidationError
import pytest

from app.constants.notifications import NotificationKind
from app.models.notification.details_models import NotificationDetails
from app.models.notification.notification_models import NotificationRequest, notification_id

_CARD = {
    "briefing_id": "brief-1",
    "date": "2026-11-18",
    "kind": "daily",
    "headline": "Three things today",
    "edition": {"image_url": "https://cdn.test/e.png", "fold": None, "paper": None},
    "edition_name": "Swiss",
    "stamp_city_name": None,
    "needs_you_count": 1,
}

#: The details each producer sends, as they arrive from JSON or the database.
PRODUCER_DETAILS: dict[str, dict[str, object]] = {
    "brief edition (briefing/delivery)": {
        "kind": "briefing_daily",
        "brief_url": "https://heygaia.link/b",
        "card": _CARD,
    },
    "weekly recap (briefing/delivery)": {
        "kind": "briefing_weekly",
        "brief_url": "https://heygaia.link/b",
        "card": {**_CARD, "kind": "weekly", "edition_name": None},
    },
    "quiet note (briefing/delivery)": {"kind": "briefing_note"},
    "a task's result, or what it needs": {"kind": "task", "task_id": "task-1"},
    "a reminder that rang (tasks/engine/telling)": {"kind": "reminder", "task_id": "task-1"},
    "one kept from before tasks, whose thing is gone": {"kind": "task", "task_id": None},
    "integration expired": {
        "kind": "integration_expired",
        "integration_id": "gmail",
        "paused_workflows": 1,
    },
    "built-in tasks set up": {
        "kind": "system_workflows_provisioned",
        "integration_display_name": "Gmail",
    },
    "memory seeded": {"kind": "memory_ready"},
    "tasks nobody touches (tasks/engine/tidying)": {"kind": "tasks_tidied"},
    "gmail personalised": {"kind": "gmail_personalized"},
    "approval waiting (hil/notify)": {
        "kind": "approval",
        "conversation_id": "conv-1",
        "approval_id": "appr-1",
    },
    "question waiting (hil/notify)": {"kind": "question", "conversation_id": "conv-1"},
    "several asks at once (ask_batch_tasks)": {"kind": "asks"},
    "browser step waiting (ask_batch_tasks)": {
        "kind": "browser_step",
        "conversation_id": "conv-1",
    },
    "brief that failed (briefing/delivery)": {"kind": "brief_failed"},
    "results held for a brief that will not run (briefing/held)": {"kind": "held_results"},
    "most of the allowance used": {"kind": "allowance_low"},
    "tasks paused by the allowance": {"kind": "tasks_paused"},
    "what GAIA chose to say (notification tool)": {"kind": "agent_message"},
}

REFUSED_DETAILS: dict[str, dict[str, object]] = {
    "a kind no producer declares": {"kind": "todo", "todo_id": "todo-1"},
    "no kind at all (the old free-form bag)": {"task_id": "task-1"},
    "a key its kind does not carry": {"kind": "task", "task_id": "task-1", "title": "x"},
    "a field of the wrong type": {
        "kind": "integration_expired",
        "integration_id": "gmail",
        "paused_workflows": "two",
    },
    "a required field missing": {"kind": "integration_expired", "integration_id": "gmail"},
    "an edition without its card": {"kind": "briefing_daily", "brief_url": "https://x"},
}


def _request(details: dict[str, object] | None) -> NotificationRequest:
    return NotificationRequest.model_validate(
        {
            "id": notification_id("user-1", "task", "task-1"),
            "user_id": "user-1",
            "source": "background_job",
            "content": {"title": "t", "body": "b"},
            "details": details,
        }
    )


@pytest.mark.parametrize("details", PRODUCER_DETAILS.values(), ids=PRODUCER_DETAILS.keys())
def test_each_producers_details_validate_and_round_trip(details: dict[str, object]) -> None:
    request = _request(details)

    assert request.details is not None
    assert request.details.kind == details["kind"]
    assert _request(request.details.model_dump(mode="json")).details == request.details


def test_a_notification_may_carry_no_details() -> None:
    assert _request(None).details is None


@pytest.mark.parametrize("details", REFUSED_DETAILS.values(), ids=REFUSED_DETAILS.keys())
def test_details_outside_every_kind_are_refused_at_the_boundary(
    details: dict[str, object],
) -> None:
    with pytest.raises(ValidationError, match="details"):
        _request(details)


def test_every_kind_has_exactly_one_details_model() -> None:
    (union, _discriminator) = get_args(NotificationDetails)
    kinds = [
        kind
        for model in get_args(union)
        for kind in get_args(model.model_fields["kind"].annotation)
    ]

    assert sorted(kinds) == sorted(NotificationKind)


def test_the_producer_table_covers_every_kind() -> None:
    adapter: TypeAdapter[NotificationDetails] = TypeAdapter(NotificationDetails)
    covered = {adapter.validate_python(details).kind for details in PRODUCER_DETAILS.values()}

    assert covered == set(NotificationKind)
