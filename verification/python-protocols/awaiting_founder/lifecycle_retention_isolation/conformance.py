"""Replay the retention-purge model on the real purge_expired, one Postgres statement at a time.

Real: purge_expired, its RETENTIONS, _purge's unit of work, asyncpg and a migrated Postgres
(harness/postgres.py). Seeded: two processed_webhooks rows past their retention, one past the
30-day rule and one past the 48-hour claimed rule, which the purge must remove at rules 6 and 7.
"""

from datetime import UTC, datetime, timedelta

from harness.interleave import ConformanceError, Scheduler, follow
from harness.postgres import PostgresWorld, gated_postgres
from harness.traces import Behaviour, Step

from app.constants.payments import CLAIMED_STATUS
from app.db.retention import RETENTIONS, purge_expired

ACTOR = "purge"
SEEDS = {
    "wh_processed": ("processed", timedelta(days=40)),
    "wh_claimed": (CLAIMED_STATUS, timedelta(days=3)),
}
#: The RETENTIONS index that removes each seeded row.
REMOVED_BY = {"wh_processed": 6, "wh_claimed": 7}


async def replay(behaviour: Behaviour) -> None:
    """Drive the real purge through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    now = datetime.now(UTC)

    async def take(step: Step) -> None:
        if step.action == "start":
            await scheduler.spawn(ACTOR, purge_expired(now))
            return
        fault = step.arguments[0] if step.arguments else "none"
        operation = _gate(step.action, step.state["at"])
        await scheduler.step(ACTOR, operation, None if fault == "none" else str(fault))

    async with gated_postgres(scheduler) as db:
        for webhook_id, (status, age) in SEEDS.items():
            await db.execute(
                "INSERT INTO processed_webhooks (webhook_id, event_type, status, processed_at,"
                " updated_at) VALUES ($1, 'payment.succeeded', $2, $3, $3)",
                webhook_id,
                status,
                now - age,
            )
        try:
            await follow(behaviour, take, lambda state: _check(state, db, scheduler))
        finally:
            await scheduler.close()


async def _check(state: dict[str, object], db: PostgresWorld, scheduler: Scheduler) -> None:
    committed = int(state["committed"])  # type: ignore[call-overload]
    rows = await db.fetch("SELECT webhook_id FROM processed_webhooks")
    left = {row["webhook_id"] for row in rows}
    for webhook_id, rule in REMOVED_BY.items():
        _expect(f"{webhook_id} still stored", committed <= rule, webhook_id in left)
    stage = state["stage"]
    if stage == "idle":
        return
    if stage == "done":
        _expect("the purge", "finished", scheduler.at(ACTOR))
        failed = isinstance(scheduler.outcome(ACTOR), BaseException)
        _expect("the purge raised", state["raised"], failed)
        return
    _expect("the purge is at", _gate(str(stage), state["at"]), scheduler.at(ACTOR))


def _gate(stage: str, at: object) -> str:
    """Name the gate the real purge parks on in a model stage, at RETENTIONS index at."""
    if stage == "delete":
        return f"pg.delete {RETENTIONS[int(at)].table.__tablename__}"  # type: ignore[call-overload]
    return {"commit": "pg.commit", "rollback": "pg.rollback"}[stage]


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
