"""The ARQ task envelope's deadline: a job cut off at its time limit says so.

ARQ enforces a job timeout by cancelling the task, which a wide-event boundary
records as a clean cancel. The envelope owns each task's deadline so the
cut-off reads as a failure with reason task_timeout, and ARQ's own timeout
sits past it as a backstop only.
"""

import asyncio
from collections.abc import Iterator, Mapping
import contextvars
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import cast
from unittest.mock import AsyncMock, patch

from arq import Retry
from arq.connections import ArqRedis
import arq.worker
import fakeredis.aioredis
import pytest
from sentry_sdk.types import Event
import time_machine

from app.constants.timeline import Kind, Result, Why
from app.db.timeline_context import caused_by, current_cause
from app.db.timeline_rules import NotRecorded
from app.models.timeline_models import Outcome, done, nothing, refused
from app.services.timeline.job import NoProof, OpenJob, Work
from app.workers.config.worker_settings import ARQ_BACKSTOP_GRACE_SECONDS
from app.workers.queue import TIMELINE_CAUSE_KWARG, TRACE_ID_KWARG, enqueue_worker_job
from app.workers.task_envelope import (
    OWNER_LEAVING_RESULT,
    TIMELINE_ATTRIBUTE,
    arq_function,
    arq_task,
)
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.context import (
    AnalyticsContext,
    analytics_context,
    current_analytics_context,
    worker_context,
)
from shared.py.logging import env_context
from shared.py.wide_events import log
from tests._harness.timeline import RecordedTimeline
from tests._harness.waits import never
from tests.helpers import WideEventRecorder, arq_over

pytestmark = pytest.mark.unit

USER_ID = "507f1f77bcf86cd799439011"


async def _outlives_its_deadline(ctx: Mapping[str, object]) -> str:
    await never()


async def _raises_its_own_timeout(ctx: Mapping[str, object]) -> str:
    raise TimeoutError("upstream read timed out")


async def test_a_task_cut_off_at_its_deadline_fails_with_reason_task_timeout() -> None:
    recorder = WideEventRecorder()
    wrapped = arq_task(
        _outlives_its_deadline, timeline=NotRecorded("a test job"), timeout_seconds=0.01
    )
    with (
        patch("shared.py.wide_events._loguru", recorder),
        pytest.raises(TimeoutError),
    ):
        await wrapped({"job_id": "j1", "job_try": 1})

    event = recorder.event("_outlives_its_deadline")
    assert event["outcome"] == "failed"
    assert event["reason"] == "task_timeout"
    assert event["timeout_seconds"] == 0.01


async def test_the_task_body_still_cleans_up_when_its_deadline_cuts_it_off() -> None:
    cleaned_up: list[bool] = []

    async def _holds_a_slot(ctx: Mapping[str, object]) -> None:
        try:
            await never()
        except asyncio.CancelledError:
            cleaned_up.append(True)
            raise

    with (
        patch("shared.py.wide_events._loguru", WideEventRecorder()),
        pytest.raises(TimeoutError),
    ):
        await arq_task(_holds_a_slot, timeline=NotRecorded("a test job"), timeout_seconds=0.01)({})

    assert cleaned_up == [True]


async def test_a_timeout_the_task_raised_itself_is_not_the_deadline() -> None:
    recorder = WideEventRecorder()
    with (
        patch("shared.py.wide_events._loguru", recorder),
        pytest.raises(TimeoutError),
    ):
        await arq_task(
            _raises_its_own_timeout, timeline=NotRecorded("a test job"), timeout_seconds=60
        )({})

    event = recorder.event("_raises_its_own_timeout")
    assert event["outcome"] == "failed"
    assert "reason" not in event


def test_a_task_registered_with_its_own_deadline_gets_arqs_backstop_past_it() -> None:
    registered = arq_function(
        _outlives_its_deadline,
        timeline=NotRecorded("a test job"),
        name="slow_job",
        timeout_seconds=7200,
    )

    assert registered.name == "slow_job"
    assert registered.timeout_s == 7200 + ARQ_BACKSTOP_GRACE_SECONDS


async def test_the_task_body_gets_arqs_ctx_and_the_jobs_own_arguments() -> None:
    received: list[tuple[Mapping[str, object], tuple[object, ...], dict[str, object]]] = []

    async def _records_its_call(ctx: Mapping[str, object], *args: object, **kwargs: object) -> str:
        received.append((ctx, args, kwargs))
        return "done"

    ctx = {"job_id": "j1", "job_try": 1, "redis": object()}
    with patch("shared.py.wide_events._loguru", WideEventRecorder()):
        result = await arq_task(_records_its_call, timeline=NotRecorded("a test job"))(
            ctx, "user-1", limit=5
        )

    assert result == "done"
    assert received == [(ctx, ("user-1",), {"limit": 5})]


async def test_the_propagated_trace_id_joins_the_event_and_never_reaches_the_task() -> None:
    """enqueue_worker_job appends the trace id to the job's kwargs; a task body that saw it would crash on an unexpected keyword."""
    received: list[dict[str, object]] = []

    async def _takes_no_trace_id(ctx: Mapping[str, object], **kwargs: object) -> None:
        received.append(kwargs)

    recorder = WideEventRecorder()
    with patch("shared.py.wide_events._loguru", recorder):
        await arq_task(_takes_no_trace_id, timeline=NotRecorded("a test job"))(
            {}, user_id="u1", **{TRACE_ID_KWARG: "trace-abc"}
        )

    assert received == [{"user_id": "u1"}]
    assert recorder.event("_takes_no_trace_id")["trace_id"] == "trace-abc"


async def test_a_field_only_newer_code_knows_is_ignored_and_the_job_still_runs() -> None:
    """A job outlives the code that queued it: after a rollback, one queued ahead must still run."""
    received: list[str] = []

    async def _takes_a_user(ctx: Mapping[str, object], user_id: str) -> None:
        received.append(user_id)

    recorder = WideEventRecorder()
    with patch("shared.py.wide_events._loguru", recorder):
        await arq_task(_takes_a_user, timeline=NotRecorded("a test job"))(
            {}, "u1", _gaia_from_the_future="x"
        )

    assert received == ["u1"]
    assert "_gaia_from_the_future" in str(recorder.event("_takes_a_user")["warnings"])


async def test_a_task_registered_with_its_own_deadline_is_cut_off_at_that_deadline() -> None:
    """Not at the default one: the envelope and ARQ's backstop must read the same number."""

    async def _outlives_a_zero_deadline(ctx: Mapping[str, object]) -> str:
        await never()

    registered = arq_function(
        _outlives_a_zero_deadline,
        timeline=NotRecorded("a test job"),
        name="instant_job",
        timeout_seconds=0,
    )
    recorder = WideEventRecorder()
    with (
        patch("shared.py.wide_events._loguru", recorder),
        pytest.raises(TimeoutError),
    ):
        await registered.coroutine({})

    assert recorder.event("_outlives_a_zero_deadline")["reason"] == "task_timeout"


async def test_a_task_registered_with_its_own_deadline_still_skips_an_owner_who_is_leaving() -> (
    None
):
    ran = AsyncMock()

    async def _for_someone(ctx: Mapping[str, object], user_id: str) -> str:
        return str(await ran(user_id))

    registered = arq_function(
        _for_someone, timeline=NotRecorded("a test job"), name="someones_job", timeout_seconds=60
    )
    with patch("app.workers.task_envelope._is_leaving", AsyncMock(return_value=True)):
        assert await registered.coroutine({}, "u1") == OWNER_LEAVING_RESULT
    ran.assert_not_awaited()


def test_a_registered_tasks_retry_and_result_policy_reach_arq() -> None:
    """A non-idempotent task registered with max_tries=1 must not be retried by ARQ's default of five."""
    registered = arq_function(
        _outlives_its_deadline,
        timeline=NotRecorded("a test job"),
        name="once_job",
        timeout_seconds=60,
        max_tries=1,
        keep_result=0,
    )

    assert registered.max_tries == 1
    assert registered.keep_result_s == 0


async def _report_analytics_context(ctx: Mapping[str, object]) -> AnalyticsContext:
    return current_analytics_context()


async def test_a_job_runs_as_the_agent_in_the_run_its_producer_carried() -> None:
    """Queued work is never the human acting, but keeps the trigger, surface and session that caused it."""
    carried = AnalyticsContext(
        attribution=Attribution(
            actor=Actor.USER, trigger=Trigger.INTERACTIVE, surface=EntrySurface.DESKTOP
        ),
        posthog_session_id="sess-1",
    )
    pool = AsyncMock()
    with analytics_context(carried):
        await enqueue_worker_job(pool, "report")
    # ARQ consumes its own _-prefixed controls; the task sees the rest.
    job_kwargs = {
        key: value
        for key, value in pool.enqueue_job.call_args.kwargs.items()
        if key.startswith("_gaia_") or not key.startswith("_")
    }

    with patch("shared.py.wide_events._loguru", WideEventRecorder()):
        seen = await contextvars.Context().run(
            asyncio.create_task,
            arq_task(_report_analytics_context, timeline=NotRecorded("a test job"))(
                {}, **job_kwargs
            ),
        )

    assert seen == carried.acting_as(Actor.AGENT)


async def test_a_job_nobody_attributed_is_the_workers_system_work() -> None:
    """A cron fire has no producer, so its events are system work, never left unattributed."""
    with patch("shared.py.wide_events._loguru", WideEventRecorder()):
        seen = await contextvars.Context().run(
            asyncio.create_task,
            arq_task(_report_analytics_context, timeline=NotRecorded("a test job"))({}),
        )

    assert seen == worker_context(Trigger.SYSTEM)


async def test_the_jobs_id_and_try_reach_its_wide_event() -> None:
    recorder = WideEventRecorder()

    async def _done(ctx: Mapping[str, object]) -> str:
        return "done"

    with patch("shared.py.wide_events._loguru", recorder):
        await arq_task(_done, timeline=NotRecorded("a test job"))({"job_id": "j1", "job_try": 2})

    event = recorder.event("_done")
    assert (event["job_id"], event["job_try"]) == ("j1", 2)


async def test_enqueue_hands_arq_the_job_and_every_control_unchanged() -> None:
    pool = AsyncMock()
    defer_until = datetime(2026, 10, 9, tzinfo=UTC)
    with analytics_context(worker_context(Trigger.SCHEDULE)):
        await enqueue_worker_job(
            pool,
            "process_reminder",
            "reminder-1",
            7,
            _job_id="job-1",
            _queue_name="q",
            _defer_until=defer_until,
            _defer_by=timedelta(seconds=5),
            _expires=timedelta(hours=1),
            _job_try=3,
            occurrence="o",
        )

    pool.enqueue_job.assert_awaited_once_with(
        "process_reminder",
        "reminder-1",
        7,
        _job_id="job-1",
        _queue_name="q",
        _defer_until=defer_until,
        _defer_by=timedelta(seconds=5),
        _expires=timedelta(hours=1),
        _job_try=3,
        occurrence="o",
        # JSON, not enum objects: the payload outlives this code version in Redis.
        _gaia_analytics_context={
            "attribution": {"actor": "agent", "trigger": "schedule", "surface": "worker"},
            "posthog_session_id": None,
        },
    )
    carried = pool.enqueue_job.await_args.kwargs["_gaia_analytics_context"]
    assert type(carried["attribution"]["actor"]) is str


async def _fails_outright(ctx: Mapping[str, object]) -> str:
    raise RuntimeError("database unreachable")


@pytest.fixture
def _as_the_api_process(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Identify as the API process does; its jobs run in it."""
    monkeypatch.setenv("GAIA_SERVICE_NAME", "gaia-backend")
    env_context.cache_clear()
    yield
    env_context.cache_clear()


@pytest.mark.usefixtures("_as_the_api_process")
async def test_a_failing_job_reaches_sentry_once_tagged_as_the_api(
    sentry_events: list[Event],
) -> None:
    redis = ArqRedis(connection_pool=fakeredis.aioredis.FakeRedis().connection_pool)
    worker = arq.worker.create_worker(
        {"functions": [arq_task(_fails_outright, timeline=NotRecorded("a test job"))]},
        redis_pool=redis,
        burst=True,
        poll_delay=0,
        handle_signals=False,
    )
    await redis.enqueue_job("_fails_outright")

    # fakeredis has no INFO, which arq only reads to log the server version at boot.
    with patch("arq.worker.log_redis_info", AsyncMock()):
        await worker.main()
    await redis.aclose()

    assert [
        (event["exception"]["values"][-1]["type"], event["tags"]["service"])
        for event in sentry_events
    ] == [("RuntimeError", "gaia-backend")]


@pytest.mark.regression
@time_machine.travel(datetime(2026, 12, 3, 12, 0, tzinfo=UTC), tick=False)
async def test_a_job_deferred_to_a_moment_long_past_is_queued_in_its_place() -> None:
    """Regression: past a day overdue, ARQ set the job key a negative expiry and Redis refused it."""
    redis = arq_over(fakeredis.aioredis.FakeRedis())
    start = datetime.now(UTC) - timedelta(days=2)

    job = await enqueue_worker_job(redis, "overdue", _job_id="overdue-1", _defer_until=start)

    assert job is not None
    (queued,) = await redis.queued_jobs()
    assert queued.score == int(start.timestamp() * 1000)
    assert await redis.pttl("arq:job:overdue-1") == 24 * 60 * 60 * 1000
    await redis.aclose()


_NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
_DAY = timedelta(days=1)


@pytest.mark.parametrize(
    ("start", "expires"),
    [
        (_NOW - timedelta(seconds=1), _DAY),
        (_NOW, _DAY),
        (_NOW + timedelta(seconds=1), None),
    ],
)
@time_machine.travel(_NOW, tick=False)
async def test_a_start_time_now_or_past_keeps_its_key_a_day_from_now(
    start: datetime, expires: timedelta | None
) -> None:
    pool = AsyncMock()

    await enqueue_worker_job(
        pool,
        "process_reminder",
        "reminder-1",
        _job_id="job-1",
        _queue_name="q",
        _defer_until=start,
        _defer_by=timedelta(seconds=5),
        _job_try=3,
    )

    kwargs = pool.enqueue_job.await_args.kwargs
    assert kwargs["_expires"] == expires
    assert pool.enqueue_job.await_args.args == ("process_reminder", "reminder-1")
    assert (
        kwargs["_job_id"],
        kwargs["_queue_name"],
        kwargs["_defer_until"],
        kwargs["_defer_by"],
        kwargs["_job_try"],
    ) == ("job-1", "q", start, timedelta(seconds=5), 3)


@time_machine.travel(_NOW, tick=False)
async def test_an_overdue_job_keeps_the_expiry_its_caller_set() -> None:
    pool = AsyncMock()

    await enqueue_worker_job(
        pool, "f", _defer_until=_NOW - timedelta(days=2), _expires=timedelta(hours=1)
    )

    assert pool.enqueue_job.await_args.kwargs["_expires"] == timedelta(hours=1)


WORK = Work(Kind.INBOX_SCANNED, proof=NoProof("a test job"))
ARQ_CTX = {"job_id": "j1", "enqueue_time": datetime(2026, 12, 28, tzinfo=UTC)}


async def _reports(ctx: Mapping[str, object], user_id: str) -> Outcome:
    return replace(done(added=2), returned={"added": 2})


async def _reports_plainly(ctx: Mapping[str, object], user_id: str) -> Outcome:
    return nothing(Why.NOTHING_NEW)


async def test_a_job_whose_result_is_read_keeps_it_and_the_timeline_keeps_the_outcome(
    timeline: RecordedTimeline,
) -> None:
    work = Work(Kind.MEMORIES_IMPORTED, proof=NoProof("a test job"))
    queued = {"enqueue_time": datetime(2026, 12, 28, tzinfo=UTC)}

    assert await arq_task(_reports, timeline=work)({"job_id": "a", **queued}, USER_ID) == {
        "added": 2
    }
    assert (
        await arq_task(_reports_plainly, timeline=work)({"job_id": "b", **queued}, USER_ID)
        == "nothing:nothing_new"
    )

    kept, plain = timeline.of(Kind.MEMORIES_IMPORTED)
    assert kept.outcome is not None and plain.outcome is not None
    assert (kept.user_id, kept.outcome.details) == (USER_ID, {"about": {"added": 2}})
    assert plain.outcome.why is Why.NOTHING_NEW


async def test_a_queued_job_carries_what_caused_it_and_runs_caused_by_its_own_entry(
    timeline: RecordedTimeline,
) -> None:
    pool = AsyncMock()
    with caused_by("log:m1"):
        await enqueue_worker_job(pool, "job")
    await enqueue_worker_job(pool, "job")
    carried, bare = (call.kwargs for call in pool.enqueue_job.await_args_list)
    assert carried[TIMELINE_CAUSE_KWARG] == "log:m1"
    assert TIMELINE_CAUSE_KWARG not in bare

    causes: list[str | None] = []

    async def _notes_its_cause(ctx: Mapping[str, object], user_id: str) -> Outcome:
        causes.append(current_cause())
        return done()

    await arq_task(_notes_its_cause, timeline=WORK)(
        ARQ_CTX, USER_ID, **{TIMELINE_CAUSE_KWARG: "log:m1"}
    )
    assert timeline.told[0].attempt.cause == "log:m1"
    assert causes == [timeline.told[0].attempt.key]


async def test_a_job_that_logged_an_error_and_carried_on_is_told_with_it(
    timeline: RecordedTimeline,
) -> None:
    async def _shrugs(ctx: Mapping[str, object], user_id: str) -> Outcome:
        log.error("half of it failed", error="disk full")
        return done()

    await arq_task(_shrugs, timeline=WORK)(ARQ_CTX, USER_ID)
    assert timeline.told[0].outcome == Outcome(Result.DONE, message="half of it failed: disk full")


async def test_a_job_not_run_for_someone_leaving_says_so(timeline: RecordedTimeline) -> None:
    leaving = AsyncMock(return_value=True)
    with patch("app.workers.task_envelope.is_being_deleted", leaving):
        skipped = await arq_task(_reports, timeline=WORK)(ARQ_CTX, USER_ID)
    leaving.assert_awaited_once_with(USER_ID)
    assert skipped == "skipped: the owner's account is being deleted"
    assert timeline.told[0].outcome == refused(Why.ACCOUNT_LEAVING)


@pytest.mark.parametrize(
    ("raised", "words", "wait"),
    [
        (Retry(defer=30), None, timedelta(seconds=30)),
        (Retry(), None, timedelta()),
    ],
)
async def test_a_job_that_asks_to_run_again_stays_open_until_then(
    raised: Retry, words: str | None, wait: timedelta
) -> None:
    async def _again(ctx: Mapping[str, object], user_id: str) -> Outcome:
        raise raised from TimeoutError("slow")

    retry = AsyncMock()
    with patch.object(OpenJob, "retry", retry), pytest.raises(Retry):
        await arq_task(_again, timeline=WORK)(ARQ_CTX, USER_ID)
    [(cause, after)] = [call.args for call in retry.await_args_list]
    assert (type(cause), str(cause), after) == (TimeoutError, "slow", wait)


async def test_a_job_that_asks_again_with_no_reason_is_its_own_reason() -> None:
    async def _again(ctx: Mapping[str, object], user_id: str) -> Outcome:
        raise Retry(defer=1)

    retry = AsyncMock()
    with patch.object(OpenJob, "retry", retry), pytest.raises(Retry):
        await arq_task(_again, timeline=WORK)(ARQ_CTX, USER_ID)
    assert isinstance(retry.await_args_list[0].args[0], Retry)


def test_a_job_that_never_says_what_it_tells_the_timeline_does_not_load() -> None:
    undeclared = cast("NotRecorded", None)
    with pytest.raises(TypeError, match="_reports_plainly declares nothing for the timeline"):
        arq_task(_reports_plainly, timeline=undeclared)


def test_a_wrapped_job_keeps_what_it_declared() -> None:
    assert getattr(arq_task(_reports, timeline=WORK), TIMELINE_ATTRIBUTE) is WORK
