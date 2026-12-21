"""Replay the account-connect model on two real record_connected_account calls, one statement at a time.

Real: record_connected_account (the advisory lock, the account list write, the outbox row), its
unit of work, the repositories, asyncpg and a migrated Postgres (harness/postgres.py): the
advisory lock the second connect waits on is Postgres's own. Stubbed (inputs, not state): the
provider's account identity, the Composio client and analytics.
"""

from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.postgres import PostgresWorld, gated_postgres
from harness.traces import Behaviour, Step

from app.config.oauth_config import get_integration_by_id
from app.services.integrations import integration_account_lifecycle as lifecycle
from shared.py.ids import new_object_id

IDENTITIES = {
    "ca_one": {"email": "one@example.com"},
    "ca_one_b": {"email": "one@example.com"},
    "ca_two": {"email": "two@example.com"},
}
ACCOUNT_OF = {"r": "ca_one_b", "n": "ca_two"}
UPSERT = "pg.insert user_integrations"
OPERATION = {
    "lock": "pg.select",
    "read": "pg.select user_integrations",
    "write1": UPSERT,
    "delete": "pg.delete user_integration_accounts",
    "insert": "pg.insert user_integration_accounts",
    "write2": UPSERT,
    "outbox": "pg.insert outbox",
    "commit": "pg.commit",
}
PHASE_AT = {**OPERATION, "waiting": "blocked: pg.select", "done": "finished"}


async def _identity(
    _user_id: str, _integration: object, connected_account_id: str
) -> dict[str, str]:
    return IDENTITIES[connected_account_id]


async def replay(behaviour: Behaviour) -> None:
    """Drive the two real connects through behaviour, checking them against the model after every step."""
    scheduler = Scheduler()
    user_id = new_object_id()
    integration = get_integration_by_id("gmail")
    assert integration is not None

    async def take(step: Step) -> None:
        actor = str(step.arguments[0])
        if step.action == "start":
            work = lifecycle.record_connected_account(user_id, integration, ACCOUNT_OF[actor])
            await scheduler.spawn(actor, work)
        else:
            await scheduler.step(actor, OPERATION[step.action])

    async with gated_postgres(scheduler) as db:
        with ExitStack() as stack:
            stack.enter_context(patch.object(lifecycle, "fetch_account_identity", _identity))
            stack.enter_context(patch.object(lifecycle, "get_composio_service", AsyncMock))
            stack.enter_context(patch.object(lifecycle, "capture"))
            await db.execute(
                "INSERT INTO users (id, email) VALUES ($1, $2)", user_id, "o@example.com"
            )
            await db.execute(
                "INSERT INTO integrations (integration_id, name, description, category, managed_by)"
                " VALUES ('gmail', 'Gmail', 'mail', 'communication', 'composio')"
            )
            await lifecycle.record_connected_account(user_id, integration, "ca_one")
            try:
                await follow(behaviour, take, lambda state: _check(state, db, scheduler, user_id))
            finally:
                await scheduler.close()


async def _check(
    state: dict[str, object], db: PostgresWorld, scheduler: Scheduler, user_id: str
) -> None:
    rows = await db.fetch(
        "SELECT connected_account_id FROM user_integration_accounts WHERE user_id = $1", user_id
    )
    stored = {row["connected_account_id"] for row in rows}
    for name, key in (("ca_one", "one"), ("ca_one_b", "one_b"), ("ca_two", "two")):
        _expect(f"{name} stored", state[key], name in stored)
    owed = await db.fetch("SELECT 1 FROM outbox WHERE user_id = $1", user_id)
    _expect("a revoke is owed", state["owed"], bool(owed))
    phases = state["phase"]
    assert isinstance(phases, dict)
    for actor, phase in phases.items():
        if phase != "idle":
            _expect(f"{actor} is at", PHASE_AT[str(phase)], scheduler.at(actor))


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
