"""Writing the timeline from code: a store that fails costs the entry and says so, never the work it is about."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.timeline import Kind, Result, Who, Why
from app.db.repositories.errors import RepositoryError
from app.models.timeline_models import Attempt, Outcome, done, failed, nothing
from app.services.timeline import writer
from tests.helpers import captured_wide_event

USER = "507f1f77bcf86cd799439011"
ATTEMPT = Attempt(Kind.WORKFLOW_RAN, "run:1", Who.SCHEDULE)
SOON = datetime(2026, 12, 28, 10, tzinfo=UTC)
PROOF = (Kind.MESSAGE_SENT, Kind.EMAIL_SENT)

Write = Callable[[Outcome], Awaitable[object]]
#: Each door: the repository call behind it, how it is used, what that call gets, and what a lost entry is named by.
DOORS: dict[str, tuple[Write, tuple[object, ...], str]] = {
    "start": (lambda _: writer.start(USER, ATTEMPT), (USER, ATTEMPT), "workflow.ran"),
    "end": (
        lambda outcome: writer.end(USER, Kind.WORKFLOW_RAN, "run:1", outcome),
        (USER, "run:1", ...),
        "workflow.ran",
    ),
    "postpone": (
        lambda outcome: writer.postpone(USER, "run:1", SOON, outcome),
        (USER, "run:1", SOON, ...),
        "run:1",
    ),
    "end_open": (
        lambda outcome: writer.end_open(USER, Kind.TODO_RAN, "todo", outcome),
        (USER, Kind.TODO_RAN, "todo", ...),
        "todo.ran",
    ),
    "tell": (
        lambda outcome: writer.tell(USER, ATTEMPT, outcome),
        (USER, ATTEMPT, ...),
        "workflow.ran",
    ),
}


@pytest.mark.parametrize("door", DOORS)
async def test_a_door_writes_what_it_was_given(door: str) -> None:
    write, given, _ = DOORS[door]
    outcome = done(steps=2)
    with patch.object(
        writer.timeline_entries_repository, door, AsyncMock(return_value="stored")
    ) as call:
        async with captured_wide_event() as event:
            answered = await write(outcome)
    call.assert_awaited_once_with(*(outcome if part is ... else part for part in given))
    assert "errors" not in event
    assert answered == ("stored" if door == "tell" else None)


@pytest.mark.parametrize("door", DOORS)
async def test_a_store_that_fails_costs_the_entry_loudly_and_not_the_work(door: str) -> None:
    write, _, named = DOORS[door]
    down = AsyncMock(side_effect=RepositoryError("the pool is empty"))
    with patch.object(writer.timeline_entries_repository, door, down):
        async with captured_wide_event() as event:
            assert await write(done()) is None
    [lost] = event["errors"]
    assert (lost["msg"], lost["what"]) == ("timeline entry lost", named)
    assert "the pool is empty" in lost["error"]


@pytest.mark.parametrize("door", ["end", "end_open", "tell"])
async def test_a_failure_no_reason_fits_is_reported_to_us(door: str) -> None:
    write, _, named = DOORS[door]
    with patch.object(writer.timeline_entries_repository, door, AsyncMock()):
        async with captured_wide_event() as event:
            await write(failed(Why.UNKNOWN, "E77: odd", code="77"))
            await write(failed(Why.UNKNOWN))
            await write(failed(Why.TIMED_OUT, "slow"))
    assert event["errors"] == [
        {"msg": "timeline reason unknown", "what": named, "code": "77", "error": "E77: odd"},
        {"msg": "timeline reason unknown", "what": named, "code": None, "error": ""},
    ]


@pytest.mark.parametrize("caused", [True, False])
async def test_a_success_stands_only_when_something_shows_it(caused: bool) -> None:
    look = AsyncMock(return_value=caused)
    with patch.object(writer.timeline_entries_repository, "caused", look):
        shown = await writer.proven(USER, "run:1", done(steps=2), PROOF)
    look.assert_awaited_once_with(USER, "run:1", PROOF)
    if caused:
        assert shown == done(steps=2)
    else:
        assert shown == Outcome(
            Result.UNCONFIRMED,
            about={"steps": 2},
            message="it ended without an error, and no message.sent or email.sent followed",
        )


@pytest.mark.parametrize(
    ("outcome", "proof"),
    [(nothing(Why.NOTHING_NEW), PROOF), (failed(Why.TIMED_OUT), PROOF), (done(), ())],
)
async def test_what_claims_no_success_or_can_show_none_is_not_doubted(
    outcome: Outcome, proof: tuple[Kind, ...]
) -> None:
    look = AsyncMock(return_value=False)
    with patch.object(writer.timeline_entries_repository, "caused", look):
        assert await writer.proven(USER, "run:1", outcome, proof) is outcome
    look.assert_not_awaited()


async def test_a_success_that_cannot_be_checked_is_believed_and_the_failed_look_reported() -> None:
    down = AsyncMock(side_effect=RepositoryError("gone"))
    outcome = done()
    with patch.object(writer.timeline_entries_repository, "caused", down):
        async with captured_wide_event() as event:
            assert await writer.proven(USER, "run:1", outcome, PROOF) is outcome
    [lost] = event["errors"]
    assert (lost["msg"], lost["what"]) == ("timeline entry lost", "run:1")
    assert "gone" in lost["error"]
