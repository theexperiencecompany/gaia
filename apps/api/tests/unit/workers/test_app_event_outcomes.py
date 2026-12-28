"""What an app event leaves on the timeline: what it set off, or why it set off nothing."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.integrations import WEBHOOK_TASK_TIMEOUT
from app.constants.timeline import Result, Why
from app.models.timeline_models import Outcome, failed
from app.models.webhook_models import ComposioWebhookEvent
from app.workers.tasks.composio_webhook_tasks import dispatch_trigger_event

MODULE = "app.workers.tasks.composio_webhook_tasks"
EVENT = ComposioWebhookEvent.model_construct(
    user_id="507f1f77bcf86cd799439011",
    type="GMAIL_NEW_GMAIL_MESSAGE",
    trigger_id="t",
    trigger_nano_id="ti_1",
    connection_nano_id="ca_1",
    data={},
)


@pytest.mark.parametrize(
    ("matched", "queued", "todos_asked", "result", "why", "about"),
    [
        (2, 2, True, Result.DONE, None, {"workflows": 2}),
        (3, 1, True, Result.DONE, None, {"workflows": 1}),
        (0, 0, True, Result.NOTHING, Why.NO_MATCH, {"matched": 0}),
        (2, 0, True, Result.NOTHING, Why.FILTERED_OUT, {"matched": 2}),
        (1, 1, False, Result.FAILED, Why.OUR_ERROR, {}),
    ],
)
async def test_an_event_says_what_it_set_off_or_why_nothing(
    matched: int,
    queued: int,
    todos_asked: bool,
    result: Result,
    why: Why | None,
    about: dict[str, int],
) -> None:
    handler = MagicMock()
    handler.process_event = AsyncMock(
        return_value={
            "status": "success",
            "message": "",
            "matched": matched,
            "queued": queued,
            "todos_asked": todos_asked,
        }
    )
    with (
        patch(f"{MODULE}.get_handler_by_event", return_value=handler),
        patch(f"{MODULE}.event_account", AsyncMock(return_value=None)),
    ):
        outcome = await dispatch_trigger_event({}, EVENT)
    assert (outcome.result, outcome.why, dict(outcome.about)) == (result, why, about)


@pytest.mark.parametrize(
    ("error", "ended"),
    [
        (
            TimeoutError(),
            failed(Why.TIMED_OUT, f"not sorted within {WEBHOOK_TASK_TIMEOUT} seconds"),
        ),
        (KeyError("x"), failed(Why.OUR_ERROR, "KeyError: 'x'")),
    ],
)
async def test_an_event_that_could_not_be_sorted_says_why(error: Exception, ended: Outcome) -> None:
    handler = MagicMock(process_event=AsyncMock(side_effect=error))
    with (
        patch(f"{MODULE}.get_handler_by_event", return_value=handler),
        patch(f"{MODULE}.event_account", AsyncMock(return_value=None)),
    ):
        assert await dispatch_trigger_event({}, EVENT) == ended


async def test_an_event_the_todos_were_never_asked_about_is_our_fault() -> None:
    result = {"status": "success", "message": "", "matched": 1, "queued": 1, "todos_asked": False}
    handler = MagicMock(process_event=AsyncMock(return_value=result))
    with (
        patch(f"{MODULE}.get_handler_by_event", return_value=handler),
        patch(f"{MODULE}.event_account", AsyncMock(return_value=None)),
    ):
        assert await dispatch_trigger_event({}, EVENT) == failed(
            Why.OUR_ERROR, "the todos watching for this were never asked"
        )
