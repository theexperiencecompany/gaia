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
    resumed: Counter[object] = Counter()
    asks: dict[str, WaitDocument] = {}

    async def resume(wait: WaitDocument) -> None:
        await scheduler.gate("resume")
        resumed[wait.created_at] += 1

    async def take(step: Step) -> None:
        actor = str(step.arguments[0])
        if step.action != "start":
            await scheduler.step(actor, OPERATION[step.action])
        elif actor == "k":
            await scheduler.spawn(actor, wait_repository.keep(KEY, UPDATE))
        else:
            ctx = {"job_id": f"job-{actor}", "job_try": 1}
            await scheduler.spawn(actor, wait_tasks.resume_waiter(ctx, USER, asks["first"].id))  # type: ignore[arg-type]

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
                    behaviour, take, lambda state: _check(state, db, scheduler, resumed, first)
                )
            finally:
                await scheduler.close()


async def _check(
    state: dict[str, object],
    db: PostgresWorld,
    scheduler: Scheduler,
    resumed: Counter[object],
    first: WaitDocument,
) -> None:
    rows = await db.fetch("SELECT id, created_at, claimed_by FROM waits WHERE user_id = $1", USER)
    _expect("a wait is stored", state["exists"], bool(rows))
    if rows:
        _expect("the stored row is the first one", state["row_id"] == 1, rows[0]["id"] == first.id)
        _expect(
            "the stored ask is the newer one",
            state["ask"] == 2,
            rows[0]["created_at"] != first.created_at,
        )
        _expect(
            "the lease holder", state["claimed"], (rows[0]["claimed_by"] or "").removeprefix("job-")
        )
    _expect("resumes of the first ask", state["resumes_1"], resumed[first.created_at])
    _expect(
        "resumes of the second ask",
        state["resumes_2"],
        sum(resumed.values()) - resumed[first.created_at],
    )
    phases = state["phase"]
    assert isinstance(phases, dict)
    for actor, phase in phases.items():
        if phase != "idle":
            _expect(f"{actor} is at", PHASE_AT[str(phase)], scheduler.at(actor))


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
