"""The release step: the schema migrations, then every data migration a release needs, in order, each once.

A one-off process of the new image that finishes before that image serves: GAIA Cloud runs
it as a Swarm job before the stack rolls (scripts/ci/deploy.sh migrate); the self-host
compose runs it before the API and worker start.

With --apply it first brings Alembic's schema and LangGraph's tables to this release and re-asserts
every role's session timeouts (app/db/role_timeouts.py); it is the only process that runs DDL
outside development, so only it needs a role that may. Dry run unless
--apply. With --apply the data steps hold the release lock (app/db/deploy_steps.py),
so a second runner waits and then finds the steps applied; each finished step is recorded in
deploy_steps and never re-runs. A failed step records nothing and stops the sequence loudly;
the next run retries it.

    cd apps/api && uv run python -m scripts.post_deploy [--apply]
"""

import asyncio
from collections.abc import Awaitable, Callable

from sqlalchemy import exists, select, text
from sqlalchemy.pool import NullPool

from app.config.settings import settings
from app.core.provider_registration import boot_process
from app.db.deploy_steps import release_lock
from app.db.postgresql import create_postgres_engine, run_with_postgres
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.deploy_steps import deploy_steps_repository
from app.db.role_timeouts import LOGIN_ROLE, apply_role_timeouts, role_timeouts
from app.db.schema_migrations import not_valid_constraints, validate_constraints
from app.db.schema_release import migrate_schema
from app.db.tables.memory import MemoryRecord
from app.db.vector.memory_fill import fill_memory_vectors
from app.memory.pg_store._session import memory_session
from app.services.workflow.scheduler import workflow_scheduler
from scripts._cli import apply_requested
from scripts.backfill_last_active_at import backfill as backfill_last_active_at
from scripts.clear_default_reminder_cutoffs import clear_default_reminder_cutoffs
from scripts.clear_email_derived_names import clear_email_derived_names
from scripts.drain_browser_jobs import migrate as drain_browser_jobs
from scripts.provision_daily_briefings import rollout as provision_daily_briefings
from scripts.reindex_vectors import run as fill_user_vectors

#: The release step that copied conversation chunks out of ChromaDB, which this release no longer ships.
CHUNK_MIGRATION_MARKER = "fill_memory_vectors"
CHUNK_MIGRATION_MESSAGE = (
    "This install has data but skipped the release that moved conversation history out of "
    "ChromaDB, and this release can no longer read it. Install the last release that still "
    "includes ChromaDB, run it once, then update: "
    "`npm install -g @heygaia/cli@<that version> && gaia update`, then update to the latest "
    "CLI and run `gaia update` again."
)


async def _has_memories() -> bool:
    async with memory_session() as session:
        return bool(
            (await session.execute(select(exists().where(MemoryRecord.id.is_not(None))))).scalar()
        )


async def _has_data_to_migrate() -> bool:
    """Whether the install holds any memory or conversation, so a fresh install has nothing to carry over."""
    return await _has_memories() or await conversation_repository.any_exist()


async def require_chunk_migration(**_: bool) -> None:
    """Refuse to release over an existing install that never ran the step that moved its chunks off ChromaDB."""
    if CHUNK_MIGRATION_MARKER in await deploy_steps_repository.applied_names():
        return
    if await _has_data_to_migrate():
        raise RuntimeError(CHUNK_MIGRATION_MESSAGE)


async def validate_not_valid_constraints(*, apply: bool) -> None:
    """Check every row against the keys a migration added NOT VALID, now that their parents are loaded."""
    engine = create_postgres_engine(
        settings.POSTGRES_MIGRATION_URL or settings.POSTGRES_URL, poolclass=NullPool
    )
    try:
        async with engine.begin() as connection:
            if apply:
                validated = await connection.run_sync(validate_constraints)
            else:
                validated = [
                    f"{constraint.table} {constraint.name}"
                    for constraint in await connection.run_sync(not_valid_constraints)
                ]
    finally:
        await engine.dispose()
    print(f"  {len(validated)} constraints {'validated' if apply else 'to validate'}")


async def _login_role(url: str) -> str:
    engine = create_postgres_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return str(await connection.scalar(text(LOGIN_ROLE)))
    finally:
        await engine.dispose()


async def set_role_timeouts() -> None:
    """Give the app and migrator roles their session timeouts, as the migrator, which may alter them."""
    migration_url = settings.POSTGRES_MIGRATION_URL or settings.POSTGRES_URL
    roles = role_timeouts(
        await _login_role(settings.POSTGRES_URL), await _login_role(migration_url)
    )
    engine = create_postgres_engine(migration_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await apply_role_timeouts(connection, roles)
    finally:
        await engine.dispose()
    print(f"  role timeouts set for {sorted(roles)}")


#: Order matters: activity is backfilled before dormancy reads it, and briefs are provisioned
#: before the desk follows them. A migration reads only the fields it rewrites, never a whole old row.
POST_DEPLOY_STEPS: tuple[tuple[str, Callable[..., Awaitable[object]]], ...] = (
    ("validate_not_valid_constraints", validate_not_valid_constraints),
    ("backfill_last_active_at", backfill_last_active_at),
    ("provision_daily_briefings", provision_daily_briefings),
    ("clear_email_derived_names", clear_email_derived_names),
    ("require_chunk_migration", require_chunk_migration),
    ("fill_postgres_memory_vectors", fill_memory_vectors),
    ("fill_user_vectors", fill_user_vectors),
    ("drain_browser_jobs", drain_browser_jobs),
    ("clear_default_reminder_cutoffs", clear_default_reminder_cutoffs),
)


def _waiting() -> None:
    print("  another runner is applying the release, waiting")


async def run_post_deploy(apply: bool) -> list[str]:
    """Run every step not yet applied, in order; return the names this run applied."""
    if not apply:
        done = await deploy_steps_repository.applied_names()
        pending = [(name, step) for name, step in POST_DEPLOY_STEPS if name not in done]
        print(f"[DRY RUN] pending steps: {[name for name, _ in pending]}")
        for _, step in pending:
            await step(apply=False)
        return []
    applied: list[str] = []
    async with release_lock(on_wait=_waiting):
        done = await deploy_steps_repository.applied_names()
        pending = [(name, step) for name, step in POST_DEPLOY_STEPS if name not in done]
        print(f"[APPLY] pending steps: {[name for name, _ in pending]}")
        for name, step in pending:
            await step(apply=True)
            await deploy_steps_repository.mark_applied(name)
            applied.append(name)
            print(f"  {name}: applied")
    return applied


async def release(apply: bool) -> list[str]:
    """Migrate the schema, then run the steps with the workflow scheduler's ARQ pool open, so a workflow a step arms is queued now."""
    if apply:
        await migrate_schema()
        await set_role_timeouts()
    # The steps read Postgres and the embedders through the lazy providers, which only a boot registers.
    boot_process()
    await workflow_scheduler.initialize()
    try:
        return await run_post_deploy(apply)
    finally:
        await workflow_scheduler.close()


if __name__ == "__main__":
    asyncio.run(run_with_postgres(release(apply=apply_requested(__doc__))))
