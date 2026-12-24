"""Replay the restore-against-erase model on the real restore_account and erase_due_accounts, statement by statement.

Real: restore_account, erase_due_accounts and its per-account handling, their units of work, the
account_deletions and users repositories, asyncpg and a migrated Postgres (harness/postgres.py),
so every lock wait, SKIP LOCKED and re-check is Postgres's own. Stubbed: the outside stores, one
gate that works or raises; the last transaction's summary, reduced to its users lock and delete;
the user read and cache refresh, which go through Redis; and analytics.
"""

from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.postgres import PostgresWorld, gated_postgres
from harness.traces import Behaviour, Step
from sqlalchemy import delete

from app.constants.error_codes import ACCOUNT_ERASURE_STARTED
from app.db.repositories.users import user_repository
from app.db.tables.identity import UserRow
from app.db.unit_of_work import current_unit, unit_of_work
from app.services.account_deletion import job, lifecycle
from app.utils.errors import AppError

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
RESTORER = "r"

_LOCK_USER = "pg.select users"
_ROW_DELETE = "pg.delete account_deletions"
_ROW_UPDATE = "pg.update account_deletions"
#: The gate each restore action steps, and each phase between steps waits at.
RESTORE_AT = {
    "lock": _LOCK_USER,
    "wait_user": f"blocked: {_LOCK_USER}",
    "withdraw": _ROW_DELETE,
    "wait_row": f"blocked: {_ROW_DELETE}",
    "look": "pg.select account_deletions",
    "commit": "pg.commit",
    "refuse": "pg.rollback",
}
RUN_AT = {
    "claim": _ROW_UPDATE,
    "commit_claim": "pg.commit",
    "commit_nothing": "pg.commit",
    "erase": "erase",
    "lock": _LOCK_USER,
    "wait_user": f"blocked: {_LOCK_USER}",
    "delete": "pg.delete users",
    "commit_delete": "pg.commit",
    "fail": _ROW_UPDATE,
    "wait_fail": f"blocked: {_ROW_UPDATE}",
    "commit_fail": "pg.commit",
}


class _World:
    """The stores outside Postgres, and whether the erase about to run works."""

    def __init__(self, scheduler: Scheduler) -> None:
        self.scheduler = scheduler
        self.outside = "kept"
        self.works = True

    async def erase(self, _user: object) -> None:
        await self.scheduler.gate("erase")
        self.outside = "erased"
        if not self.works:
            raise RuntimeError("a store is away")
        await _delete_account()


@unit_of_work
async def _delete_account() -> None:
    if await user_repository.lock(USER_ID):
        await current_unit().execute(delete(UserRow).where(UserRow.id == USER_ID))


async def _seed(db: PostgresWorld) -> None:
    await db.execute("INSERT INTO users (id, email) VALUES ($1, 'leaving@example.com')", USER_ID)
    await db.execute(
        "INSERT INTO account_deletions"
        " (user_id, requested_at, erase_after, surface, plan, had_subscription)"
        " VALUES ($1, now() - interval '14 days', now() - interval '1 minute', 'web', 'free', false)",
        USER_ID,
    )


async def replay(behaviour: Behaviour) -> None:
    """Drive the real restore and runs through behaviour, checking them against the model after every step."""
    scheduler = Scheduler()
    world = _World(scheduler)

    async with gated_postgres(scheduler) as db:
        await _seed(db)

        async def take(step: Step) -> None:
            if step.action == "ask_restore":
                await scheduler.spawn(RESTORER, lifecycle.restore_account(USER_ID))
            elif step.action.startswith("r_"):
                await scheduler.step(RESTORER, RESTORE_AT[step.action.removeprefix("r_")])
            elif step.action == "lapse":
                await db.execute("UPDATE account_deletions SET run_after = now()")
            elif step.action == "start":
                await scheduler.spawn(str(step.arguments[0]), job.erase_due_accounts())
            elif step.action == "crash":
                await scheduler.crash(str(step.arguments[0]))
            else:
                if step.action == "erase":
                    world.works = bool(step.arguments[1])
                await scheduler.step(str(step.arguments[0]), RUN_AT[step.action])

        with ExitStack() as stack:
            stack.enter_context(patch.object(job, "ERASE_BATCH_SIZE", 1))
            stack.enter_context(patch.object(job, "erase_account", world.erase))
            stack.enter_context(patch.object(job, "user_repository", MagicMock(get=AsyncMock())))
            stack.enter_context(patch.object(user_repository, "refresh", AsyncMock()))
            stack.enter_context(patch.object(lifecycle, "capture"))
            try:
                await follow(behaviour, take, lambda state: _check(state, db, scheduler, world))
            finally:
                await scheduler.close()


async def _check(
    state: dict[str, object], db: PostgresWorld, scheduler: Scheduler, world: _World
) -> None:
    rows = await db.fetch(
        "SELECT attempts, run_after > now() AS held FROM account_deletions WHERE user_id = $1",
        USER_ID,
    )
    users = await db.fetch("SELECT id FROM users WHERE id = $1", USER_ID)
    _expect("row", state["row"], "waiting" if rows else "gone")
    if rows:
        _expect("attempts", state["attempts"], rows[0]["attempts"])
        _expect("held", state["held"], rows[0]["held"])
    _expect("user", state["user"], "there" if users else "gone")
    _expect("outside", state["outside"], world.outside)
    restorer, phases = str(state["restorer"]), state["phase"]
    assert isinstance(phases, dict)
    if restorer == "done":
        _expect("the restore's answer", state["answer"], _answer(scheduler.outcome(RESTORER)))
    elif restorer != "idle":
        _expect("the restore is at", RESTORE_AT[restorer], scheduler.at(RESTORER))
    for run, phase in phases.items():
        if phase in ("done", "crashed"):
            _expect(f"{run} ended", "finished", scheduler.at(run))
        elif phase != "idle":
            _expect(f"{run} is at", RUN_AT[str(phase)], scheduler.at(run))


def _answer(outcome: object) -> str:
    if outcome is None:
        return "restored"
    if isinstance(outcome, AppError) and outcome.code == ACCOUNT_ERASURE_STARTED:
        return "refused"
    return repr(outcome)


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
