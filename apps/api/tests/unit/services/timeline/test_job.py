"""How a job's entry opens: known by its run, on the thing it is about, for the person it belongs to."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from pydantic import BaseModel
import pytest
import time_machine

from app.constants.timeline import Kind, Who, Why
from app.db.repositories.timeline_entries import ThingTold
from app.db.tables.productivity import ReminderRow
from app.models.timeline_models import Attempt, Outcome, done, failed, unconfirmed
from app.services.timeline import job
from app.services.timeline.job import NoProof, OpenJob, Work, WorkAttempt, arq_attempt, open_work
from tests._harness.timeline import RecordedTimeline

USER, OWNER = "507f1f77bcf86cd799439011", "507f1f77bcf86cd799439012"
NOW = datetime(2026, 12, 28, 10, tzinfo=UTC)
WORK = Work(Kind.INBOX_SCANNED, proof=NoProof("a test"))
RUN = WorkAttempt(run="j:1", who=Who.SCHEDULE, cause="log:m1", timeout_seconds=90, due_at=NOW)


def test_a_run_is_known_by_its_job_and_the_moment_it_was_queued() -> None:
    queued = datetime(2026, 12, 28, 9, 0, 0, 250_000, tzinfo=UTC)
    due = NOW + timedelta(minutes=5)
    ctx = {"job_id": "j", "enqueue_time": queued, "score": int(due.timestamp() * 1000), "redis": 1}
    with patch.object(job, "who_started", return_value=Who.APP):
        assert arq_attempt(ctx, 90, "log:m1") == WorkAttempt(
            run=f"j:{int(queued.timestamp())}250",
            who=Who.APP,
            cause="log:m1",
            timeout_seconds=90,
            due_at=due,
        )
        undated = arq_attempt({"job_id": "j", "enqueue_time": queued}, 90, None)
    assert undated is not None and undated.due_at is None


@pytest.mark.parametrize("ctx", [{}, {"job_id": "j"}, {"enqueue_time": NOW}])
def test_a_job_called_directly_is_no_run(ctx: dict[str, object]) -> None:
    assert arq_attempt(ctx, 90, None) is None


class _Inner(BaseModel):
    user_id: str


class _NoOnes(BaseModel):
    size: int


class _Payload(BaseModel):
    number: int = 1
    event: _Inner


@pytest.mark.parametrize(
    ("arguments", "given"),
    [
        ({"user_id": USER}, None),
        ({"count": 3}, USER),
        ({"count": 3, "event": _Inner(user_id=USER)}, None),
        ({"payload": _Payload(event=_Inner(user_id=USER))}, None),
    ],
    ids=["named", "given by the caller", "in what it carries", "deep in what it carries"],
)
async def test_a_job_opens_for_whom_it_is_with_the_time_it_may_take(
    timeline: RecordedTimeline, arguments: dict[str, object], given: str | None
) -> None:
    with time_machine.travel(NOW, tick=False):
        opened = await open_work(WORK, arguments, RUN, user_id=given)
    assert opened == OpenJob(USER, "inbox.scanned:j:1", WORK, 90)
    [told] = timeline.told
    assert (told.user_id, told.attempt) == (
        USER,
        Attempt(
            what=Kind.INBOX_SCANNED,
            key="inbox.scanned:j:1",
            who=Who.SCHEDULE,
            cause="log:m1",
            due_at=NOW,
            ends_by=NOW + timedelta(seconds=90),
        ),
    )


async def test_a_job_for_nobody_tells_nobody(timeline: RecordedTimeline) -> None:
    assert await open_work(WORK, {"count": 3, "ids": ["a"]}, RUN) is None
    assert await open_work(WORK, {"payload": _NoOnes(size=2)}, RUN) is None
    assert timeline.told == []


@pytest.mark.parametrize("thing", [ThingTold(user_id=OWNER, name="Pay rent"), None])
async def test_a_job_on_a_stored_thing_is_its_owners_under_its_name(
    timeline: RecordedTimeline, thing: ThingTold | None
) -> None:
    on_a_reminder = Work(Kind.REMINDER_SENT, proof=NoProof("a test"), on=ReminderRow)
    read = AsyncMock(return_value=thing)
    with patch.object(job.timeline_entries_repository, "told_as", read):
        opened = await open_work(on_a_reminder, {"reminder_id": "r1", "user_id": USER}, RUN)
    read.assert_awaited_once_with(ReminderRow, "r1")
    [told] = timeline.told
    named = ("Pay rent", OWNER) if thing else (None, USER)
    assert (told.attempt.on_id, told.attempt.on_name, told.user_id) == ("r1", *named)
    assert opened is not None and opened.user_id == told.user_id


async def test_a_job_ends_with_what_it_logged_when_it_says_nothing_itself(
    timeline: RecordedTimeline,
) -> None:
    async def ended(outcome: Outcome, *errors: str) -> Outcome | None:
        timeline.told.clear()
        opened = await open_work(WORK, {"user_id": USER}, RUN)
        assert opened is not None
        await opened.end(outcome, errors=errors)
        return timeline.told[0].outcome

    assert await ended(done(pages=2)) == done(pages=2)
    assert await ended(done(), "first", "second") == Outcome(done().result, message="first")
    assert await ended(failed(Why.TIMED_OUT, "slow"), "first") == failed(Why.TIMED_OUT, "slow")


async def test_a_job_that_must_show_proof_is_doubted_without_it(timeline: RecordedTimeline) -> None:
    proven = Work(Kind.HELLO_SENT, proof=(Kind.MESSAGE_SENT,))
    opened = await open_work(proven, {"user_id": USER}, RUN)
    assert opened is not None
    await opened.end(done())
    assert timeline.told[0].outcome == unconfirmed(
        message="it ended without an error, and no message.sent followed"
    )


async def test_a_retry_keeps_the_entry_open_for_the_wait_and_the_next_try() -> None:
    postpone = AsyncMock()
    opened = OpenJob(USER, "k", WORK, 90)
    with patch.object(job, "postpone", postpone), time_machine.travel(NOW, tick=False):
        await opened.retry(TimeoutError("slow"), timedelta(seconds=30))
    postpone.assert_awaited_once_with(
        USER, "k", NOW + timedelta(seconds=120), failed(Why.TIMED_OUT, "TimeoutError: slow")
    )
