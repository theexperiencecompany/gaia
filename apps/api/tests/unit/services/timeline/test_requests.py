"""The entry a failed request leaves, whole, and the errors a request or job logged and carried on from."""

from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
import time_machine

from app.constants.timeline import Kind, Who, Why
from app.db.timeline_context import caused_by
from app.models.timeline_models import Attempt, Outcome, failed, refused, unconfirmed
from app.services.timeline import requests
from shared.py.wide_events import log
from tests.helpers import captured_wide_event
from tests.unit.services.timeline.doors import calls_to_writer

USER = "507f1f77bcf86cd799439011"
KOLKATA = ZoneInfo("Asia/Kolkata")


@pytest.mark.parametrize(
    ("status", "ended"),
    [
        (402, refused(Why.NO_PLAN, status=402)),
        (408, failed(Why.TIMED_OUT, "save: disk full", code="408")),
        (400, failed(Why.BAD_INPUT, "save: disk full", code="400")),
        (500, failed(Why.OUR_ERROR, "save: disk full", code="500")),
        (200, unconfirmed(Why.OUR_ERROR, "save: disk full")),
    ],
)
async def test_a_failed_request_is_told_whole(status: int, ended: Outcome) -> None:
    asked = Attempt(
        what=Kind.REQUEST_MADE,
        key="request.made:POST /todos:202612280959",
        who=Who.USER,
        on_id="POST /todos",
        on_name="Save a todo",
        cause="log:m1",
    )
    with (
        calls_to_writer(requests) as calls,
        caused_by("log:m1"),
        patch.object(requests, "who_acted", return_value=Who.USER),
        # A server whose own clock is not UTC still keys the minute in UTC.
        time_machine.travel(datetime(2026, 12, 28, 15, 29, 59, tzinfo=KOLKATA), tick=False),
    ):
        async with captured_wide_event():
            log.error("save", error="disk full")
            await requests.record_request(USER, "POST", "/todos", "Save a todo", status)
    assert calls == [("tell", (USER, asked, ended))]


@pytest.mark.parametrize(
    ("method", "status"), [("GET", 400), ("POST", 404), ("GET", 200), ("POST", 401)]
)
async def test_what_the_app_handles_itself_or_nobody_asked_to_change_is_not_told(
    method: str, status: int
) -> None:
    with calls_to_writer(requests) as calls:
        async with captured_wide_event():
            log.error("save", error="disk full")
            await requests.record_request(USER, method, "/todos", "Todos", status)
    assert calls == []


async def test_the_errors_logged_are_told_in_order_without_their_secrets() -> None:
    async with captured_wide_event():
        assert requests.errors_logged() == []
        log.error("only words")
        log.error("sent", error="token=abc")
        assert requests.errors_logged() == ["only words", "sent: token=[hidden]"]
