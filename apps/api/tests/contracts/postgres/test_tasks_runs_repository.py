"""What each read of the runs table finds, and how a run is taken, kept alive and closed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import Find, finds_only_these

from app.constants.tasks import RunCause, TaskAssignee
from app.db.repositories.task_runs import task_run_repository as runs
from app.db.repositories.tasks import task_repository as tasks
from app.models.brief_pool_models import RunsPerDay
from app.models.external_ref_models import ExternalRefSource
from app.models.task_models import LatestRun, TaskDocument, TaskRunDocument, TaskRunUpdate
from app.models.workflow_execution_models import RunEndReason, RunMode
from shared.py.ids import new_object_id

ME, OTHER = "6812f0b3c9a14e2b7d5a9b01", "6812f0b3c9a14e2b7d5a9b02"
#: Each person's own task, one more of mine, and the kinds of work GAIA gives itself.
MINE, MINE_TOO, THEIRS = "task-mine", "task-mine-too", "task-theirs"
THE_BRIEF, A_THREAD = "task-brief", "task-thread"
NOW = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
MINUTE, DAY = timedelta(minutes=1), timedelta(days=1)
CALLED = {"trace": [{"tool_name": "GMAIL_SEND_EMAIL", "args": {}}]}
LIVE = {"status": "running", "completed_at": None, "lease_expires_at": NOW}
FAILED = {"status": "failed", "end_reason": RunEndReason.AGENT_ERROR}
RETRY = {**FAILED, "changed_something": False}
WORDS = "the hash of its words"
WHOLE = {**CALLED, "task_hash": WORDS}
THEIR_RUN = {"task_id": THEIRS, "user_id": OTHER}


@pytest.fixture(autouse=True)
async def _people(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    for person in (ME, OTHER):
        await make_user(person)
    for task_id, fields in {
        MINE: {},
        MINE_TOO: {},
        THEIRS: {"user_id": OTHER},
        THE_BRIEF: {"system_key": "daily_briefing"},
        A_THREAD: {"external_ref_source": ExternalRefSource.GMAIL_THREAD, "external_ref_id": "t"},
    }.items():
        given = {"title": task_id, "user_id": ME, "assignee": TaskAssignee.GAIA, "created_at": NOW}
        await tasks.create(TaskDocument.model_validate({"id": task_id, **given, **fields}))


async def _ran(**fields: object) -> str:
    """Store a run of my task that worked, unless fields say otherwise; return its id."""
    given = {
        "id": new_object_id(),
        "user_id": ME,
        "task_id": MINE,
        "cause": RunCause.MANUAL,
        "status": "success",
        "started_at": NOW,
        "completed_at": NOW,
    }
    return (await runs.create(TaskRunDocument.model_validate({**given, **fields}))).id


READS = {
    "a page": Find(
        lambda limit: runs.page(ME, MINE, limit=limit),
        [{"id": "b"}, {"id": "a"}, {"started_at": NOW - DAY}],
        [{"id": "c", "task_id": MINE_TOO}],
        is_limited=True,
    ),
    "the page after": Find(
        lambda limit: runs.page(ME, MINE, limit=limit, before=NOW),
        [{"started_at": NOW - MINUTE}, {"started_at": NOW - DAY}],
        [{"started_at": NOW}, {"task_id": MINE_TOO}],
        is_limited=True,
    ),
    "the ones that ran": Find(
        lambda limit: runs.that_ran(ME, MINE, limit=limit, besides="the one now"),
        [{"id": "b"}, {"id": "a", **FAILED}, {"started_at": NOW - DAY}],
        [
            {"id": "the one now"},
            {"id": "c", "task_id": MINE_TOO},
            {"id": "d", **LIVE},
            {"id": "e", "status": "skipped", "end_reason": RunEndReason.UNPAID},
        ],
        is_limited=True,
    ),
    "a user's since": Find(
        lambda limit: runs.of_user_since(ME, NOW - DAY, limit=limit),
        [{"task_id": MINE_TOO}, {"started_at": NOW - DAY}],
        [
            THEIR_RUN,
            {"started_at": NOW - DAY - MINUTE},
            {"task_id": THE_BRIEF},
            {"task_id": A_THREAD},
        ],
        is_limited=True,
    ),
    "with their calls": Find(
        lambda limit: runs.recent_with_trace(MINE, ME, limit=limit),
        [CALLED, {**CALLED, **FAILED, "started_at": NOW - DAY}],
        [
            {"trace": []},
            {"task_id": MINE_TOO},
            LIVE,
            {"status": "skipped", "end_reason": RunEndReason.NOT_CONNECTED},
        ],
        is_limited=True,
    ),
    "done well by the agent": Find(
        lambda limit: runs.done_by_agent(MINE, ME, WORDS, limit=limit),
        [WHOLE, {**WHOLE, "run_mode": RunMode.REPLAY_FALLBACK, "started_at": NOW - DAY}],
        [
            {"task_id": MINE_TOO},
            {"task_hash": "other words"},
            {"task_hash": None},
            FAILED,
            {"run_mode": RunMode.REPLAY},
            {"trace": []},
        ],
        is_limited=True,
    ),
    "gone quiet": Find(
        lambda limit: runs.lost(NOW, limit=limit),
        [
            {**LIVE, "lease_expires_at": NOW - DAY},
            {**LIVE, **THEIR_RUN, "lease_expires_at": NOW - MINUTE},
        ],
        [{"task_id": MINE_TOO, "lease_expires_at": NOW}],
        is_limited=True,
    ),
    "to try again": Find(
        lambda limit: runs.due_retries(NOW, limit=limit),
        [{**RETRY, "retry_at": NOW - DAY}, {**RETRY, **THEIR_RUN, "retry_at": NOW}],
        [{"task_id": MINE_TOO, "retry_at": NOW + MINUTE}, {"retry_at": None}],
        is_limited=True,
    ),
}


@pytest.mark.parametrize("find", READS.values(), ids=READS)
async def test_a_read_finds_what_its_name_says_and_nothing_like_it(find: Find) -> None:
    await finds_only_these(find, _ran)


async def test_nobody_reads_another_persons_runs() -> None:
    await _ran(**WHOLE)

    assert await runs.page(OTHER, MINE, limit=5) == []
    assert await runs.that_ran(OTHER, MINE, limit=5) == []
    assert await runs.recent_with_trace(MINE, OTHER, limit=5) == []
    assert await runs.done_by_agent(MINE, OTHER, WORDS, limit=5) == []


@pytest.mark.usefixtures("scans_in_heap_order")
async def test_the_newest_run_of_each_task_is_read_with_how_many_there_were() -> None:
    _, newest, _ = [
        await _ran(
            started_at=NOW - day * DAY,
            **FAILED,
            summary=f"Tried {day} days ago",
            changed_something=False,
            retry_at=NOW + DAY if day == 0 else None,
        )
        for day in (2, 0, 1)
    ]
    other = await _ran(task_id=MINE_TOO)

    assert await runs.latest(ME, [MINE, MINE_TOO, THE_BRIEF]) == {
        MINE: LatestRun(
            task_id=MINE,
            id=newest,
            status="failed",
            started_at=NOW,
            completed_at=NOW,
            summary="Tried 0 days ago",
            changed_something=False,
            retry_at=NOW + DAY,
            run_count=3,
        ),
        MINE_TOO: LatestRun(
            task_id=MINE_TOO,
            id=other,
            status="success",
            started_at=NOW,
            completed_at=NOW,
            run_count=1,
        ),
    }
    assert await runs.latest(ME, []) == {}
    assert await runs.latest(OTHER, [MINE]) == {}


async def test_each_days_runs_are_counted_by_how_they_ended() -> None:
    days = [NOW - 2 * DAY, NOW - DAY, NOW]
    for fields in (
        {"started_at": days[0]},
        {"started_at": days[1] - MINUTE},
        {"started_at": days[1], **FAILED},
        {"started_at": days[2] - MINUTE},
        # Outside the window, another person's, GAIA's own work, and one that neither worked nor failed.
        {"started_at": days[0] - MINUTE},
        {"started_at": days[2]},
        {"started_at": days[1], **THEIR_RUN},
        {"started_at": days[1], "task_id": THE_BRIEF},
        {"started_at": days[1], "task_id": A_THREAD, **FAILED},
        {"started_at": days[1], "status": "skipped", "end_reason": RunEndReason.NOT_CONNECTED},
    ):
        await _ran(**fields)

    assert await runs.count_by_day(ME, days) == RunsPerDay(succeeded=[2, 1], failed=[0, 1])


async def test_a_run_is_taken_once_kept_alive_while_it_lives_and_closed_once() -> None:
    run_id = await _ran(**LIVE)
    other_id = await _ran(**{**LIVE, "task_id": MINE_TOO})
    later = NOW + MINUTE

    taken = await runs.begin(run_id, now=NOW, lease_expires_at=later)
    assert taken is not None
    assert (taken.id, taken.begun_at, taken.lease_expires_at) == (run_id, NOW, later)
    assert await runs.begin(run_id, now=later, lease_expires_at=later) is None

    assert await runs.renew(run_id, later + MINUTE) is True
    live = await runs.live(MINE)
    assert live is not None
    assert (live.id, live.lease_expires_at) == (run_id, later + MINUTE)

    end = TaskRunUpdate(status="success", completed_at=later, lease_expires_at=None)
    closed = await runs.close(run_id, end)
    assert closed is not None
    assert (closed.id, closed.status, closed.completed_at) == (run_id, "success", later)
    assert await runs.close(run_id, end) is None
    assert await runs.renew(run_id, later) is False
    assert await runs.live(MINE) is None

    # What was done to one run was done to no other.
    untouched = await runs.get_any(other_id)
    assert untouched is not None
    assert (untouched.status, untouched.begun_at, untouched.lease_expires_at) == (
        "running",
        None,
        NOW,
    )


async def test_a_run_closed_before_a_worker_came_for_it_is_not_begun() -> None:
    ended = await _ran()

    assert await runs.begin(ended, now=NOW, lease_expires_at=NOW + MINUTE) is None


async def test_a_waiting_retry_is_forgotten_for_its_task_alone(pg_engine: AsyncEngine) -> None:
    waiting = await _ran(**RETRY, retry_at=NOW)
    kept = await _ran(**RETRY, retry_at=NOW, task_id=MINE_TOO)
    await _ran()

    async def _versions() -> dict[str, str]:
        async with pg_engine.connect() as connection:
            rows = await connection.execute(text("SELECT id, xmin::text FROM task_runs"))
            return {row[0]: row[1] for row in rows}

    before = await _versions()
    await runs.drop_retry(MINE)
    after = await _versions()

    assert [run.id for run in await runs.due_retries(NOW, limit=10)] == [kept]
    # A task may have run thousands of times: the runs with no retry are not written again.
    assert {run_id for run_id in after if after[run_id] != before[run_id]} == {waiting}


async def test_the_runs_a_playbook_is_written_from_are_counted_as_they_are_read() -> None:
    await _ran(**WHOLE)
    await _ran(**WHOLE, started_at=NOW - DAY)
    await _ran(**{**WHOLE, "task_hash": "other words"})

    assert await runs.count_done_by_agent(MINE, ME, WORDS) == 2
    assert await runs.count_done_by_agent(MINE, OTHER, WORDS) == 0
