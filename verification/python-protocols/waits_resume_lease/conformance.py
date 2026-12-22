"""Replay the wait-lease model on two real resume_waiter jobs and a real repeat ask, one statement at a time.

Real: resume_waiter (claim, settle), WaitsRepository.keep, their units of work, asyncpg and a
migrated Postgres (harness/postgres.py). Stubbed (the thing woken, not state): _resume, the call
that picks the waiter back up, parks as the step "resume" and counts each ask it is called for.
"""

from collections import Counter
from contextlib import ExitStack
from unittest.mock import patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.postgres import PostgresWorld, gated_postgres
from harness.traces import Behaviour, Step
from tests.helpers import ensure_postgres_conversation

from app.constants.waits import WaitCondition, WaiterKind
from app.db.repositories.waits import wait_repository
from app.models.wait_models import WaitDocument, WaitKey, WaitUpdate
from app.workers.tasks import wait_tasks

USER = "6812f0b3c9a14e2b7d5a91cc"
KEY = WaitKey(
    user_id=USER,
    condition=WaitCondition.INTEGRATION_CONNECTED,
    subject_id="gmail",
    waiter=WaiterKind.CHAT,
    waiter_id="conv-1",
)
UPDATE = WaitUpdate(subject_name="Gmail", stream_id=None)
OPERATION = {
    "claim": "pg.update waits",
    "claimc": "pg.commit",
    "resume": "resume",
    "settle": "pg.delete waits",
    "settlec": "pg.commit",
    "keep": "pg.insert waits",
    "keepc": "pg.commit",
}
PHASE_AT = {
    **OPERATION,
    "waiting_claim": "blocked: pg.update waits",
    "waiting_settle": "blocked: pg.delete waits",
    "waiting_keep": "blocked: pg.insert waits",
    "done": "finished",
}


async def replay(behaviour: Behaviour) -> None:
    """Drive the real jobs and the repeat ask through behaviour, checking them against the model after every step."""
    scheduler = Scheduler()
    real_job = {"j1": "j1", "j2": "j2", "k": "k"}
    resumed: Counter[object] = Counter()
    asks: dict[str, WaitDocument] = {}

    async def resume(wait: WaitDocument) -> None:
        await scheduler.gate("resume")
        resumed[wait.created_at] += 1

    async def take(step: Step) -> None:
        actor = real_job[str(step.arguments[0])]
        if step.action != "start":
            await scheduler.step(actor, OPERATION[step.action])
        elif actor == "k":
            await scheduler.spawn(actor, wait_repository.keep(KEY, UPDATE))
        else:
            ctx = {"job_id": f"job-{actor}", "job_try": 1}
            await scheduler.spawn(actor, wait_tasks.resume_waiter(ctx, USER, asks["first"].id))

    async with gated_postgres(scheduler) as db:
        with ExitStack() as stack:
            stack.enter_context(patch.object(wait_tasks, "_resume", resume))
            stack.enter_context(patch.object(wait_tasks, "capture"))
            await db.execute("INSERT INTO users (id, email) VALUES ($1, $2)", USER, "o@example.com")
            await db.execute(
                "INSERT INTO integrations (integration_id, name, description, category, managed_by)"
                " VALUES ('gmail', 'Gmail', 'mail', 'communication', 'composio')"
            )
            await ensure_postgres_conversation(db.engine, "conv-1", USER)
            first = await wait_repository.keep(KEY, UPDATE)
            assert first is not None
            asks["first"] = first
            try:
                await follow(
                    behaviour,
                    take,
                    lambda state: _check(state, db, scheduler, resumed, first, real_job),
                )
            finally:
                await scheduler.close()


async def _check(
    state: dict[str, object],
    db: PostgresWorld,
    scheduler: Scheduler,
    resumed: Counter[object],
    first: WaitDocument,
    real_job: dict[str, str],
) -> None:
    phases = state["phase"]
    assert isinstance(phases, dict)
    _align_jobs(phases, scheduler, real_job)
    rows = await db.fetch("SELECT id, created_at, claimed_by FROM waits WHERE user_id = $1", USER)
    _expect("a wait is stored", state["exists"], bool(rows))
    if rows:
        _expect("the stored row is the first one", state["row_id"] == 1, rows[0]["id"] == first.id)
        _expect(
            "the stored ask is the newer one",
            state["ask"] == 2,
            rows[0]["created_at"] != first.created_at,
        )
        holder = (rows[0]["claimed_by"] or "").removeprefix("job-")
        _expect("the lease holder", state["claimed"], _model_job(real_job, holder))
    _expect("resumes of the first ask", state["resumes_1"], resumed[first.created_at])
    _expect(
        "resumes of the second ask",
        state["resumes_2"],
        sum(resumed.values()) - resumed[first.created_at],
    )
    for actor, phase in phases.items():
        if phase != "idle":
            _expect(f"{actor} is at", PHASE_AT[str(phase)], scheduler.at(real_job[actor]))


def _align_jobs(
    phases: dict[object, object], scheduler: Scheduler, real_job: dict[str, str]
) -> None:
    """Swap which real job plays j1 and j2 when Postgres woke the other waiter first.

    Waiters on one row race for it once its holder ends and Postgres alone picks the winner. The two
    jobs run the same code, so the model's j1 and j2 are interchangeable: relabel only when that
    makes every phase agree, so any other divergence still fails.
    """

    def agrees(jobs: dict[str, str]) -> bool:
        return all(
            PHASE_AT[str(phase)] == scheduler.at(jobs[str(actor)])
            for actor, phase in phases.items()
            if phase != "idle"
        )

    swapped = {**real_job, "j1": real_job["j2"], "j2": real_job["j1"]}
    if not agrees(real_job) and agrees(swapped):
        real_job.update(swapped)


def _model_job(real_job: dict[str, str], real: str) -> str:
    return next((model for model, name in real_job.items() if name == real), real)


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
