"""Replay the account-list model on the real record_connected_account and expire_account, one statement at a time.

Real: both functions, their units of work, the user_integrations repository, asyncpg and a
migrated Postgres (harness/postgres.py): the row lock the second writer waits on is Postgres's own.
Stubbed (inputs, not state): the provider's account identity, the Composio client, analytics, and
the integrations-file sync the expiry schedules.
"""

from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.postgres import PostgresWorld, gated_postgres
from harness.traces import Behaviour, Step

from app.config.oauth_config import get_integration_by_id
from app.services.integrations import integration_account_lifecycle as lifecycle
from app.services.integrations.integration_expiry import expire_account
from shared.py.ids import new_object_id

EXPIRY = "app.services.integrations.integration_expiry"
IDENTITIES = {
    "ca_one": {"email": "one@example.com"},
    "ca_two": {"email": "two@example.com"},
}
UPSERT = "pg.insert user_integrations"
OPERATION = {
    "lock": "pg.select",
    "read": "pg.select user_integrations",
    "readc": "pg.commit",
    "write1": UPSERT,
    "delete": "pg.delete user_integration_accounts",
    "insert": "pg.insert user_integration_accounts",
    "write2": UPSERT,
    "commit": "pg.commit",
}
PHASE_AT = {**OPERATION, "waiting": f"blocked: {UPSERT}", "done": "finished"}


async def _identity(
    _user_id: str, _integration: object, connected_account_id: str
) -> dict[str, str]:
    return IDENTITIES[connected_account_id]


async def replay(behaviour: Behaviour) -> None:
    """Drive the real connect and expiry through behaviour, checking them against the model after every step."""
    scheduler = Scheduler()
    user_id = new_object_id()
    integration = get_integration_by_id("gmail")
    assert integration is not None

    async def take(step: Step) -> None:
        actor = str(step.arguments[0])
        if step.action != "start":
            await scheduler.step(actor, OPERATION[step.action])
        elif actor == "c":
            await scheduler.spawn(
                actor, lifecycle.record_connected_account(user_id, integration, "ca_two")
            )
        else:
            await scheduler.spawn(
                actor,
                expire_account(user_id, "gmail", "ca_one", trigger="webhook", reason="revoked"),
            )

    async with gated_postgres(scheduler) as db:
        with ExitStack() as stack:
            stack.enter_context(patch.object(lifecycle, "fetch_account_identity", _identity))
            stack.enter_context(patch.object(lifecycle, "get_composio_service", AsyncMock))
            stack.enter_context(patch.object(lifecycle, "capture"))
            stack.enter_context(patch(f"{EXPIRY}.schedule_user_integrations_sync"))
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
        "SELECT connected_account_id, expired_at FROM user_integration_accounts WHERE user_id = $1",
        user_id,
    )
    stored = {row["connected_account_id"]: row["expired_at"] for row in rows}
    _expect("ca_two stored", state["stored_two"], "ca_two" in stored)
    _expect("ca_one dead", state["one_dead"], stored.get("ca_one") is not None)
    phases = state["phase"]
    assert isinstance(phases, dict)
    for actor, phase in phases.items():
        if phase != "idle":
            _expect(f"{actor} is at", PHASE_AT[str(phase)], scheduler.at(actor))


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
