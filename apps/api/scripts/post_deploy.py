"""The release step: every data migration a release needs, in order, each exactly once.

A one-off process of the new image that finishes before that image serves: GAIA Cloud runs
it as a Swarm job before the stack rolls (scripts/ci/deploy.sh migrate); the self-host
compose runs it before the API and worker start.

Dry run unless --apply. With --apply the run holds the release lock (app/db/deploy_steps.py),
so a second runner waits and then finds the steps applied; each finished step is recorded in
deploy_steps and never re-runs. A failed step records nothing and stops the sequence loudly;
the next run retries it.

    cd apps/api && uv run python -m scripts.post_deploy [--apply]
"""

import asyncio
from collections.abc import Awaitable, Callable

from app.db.deploy_steps import applied_steps, mark_applied, release_lock
from app.db.postgresql import run_with_postgres
from app.services.workflow.scheduler import workflow_scheduler
from scripts._cli import apply_requested
from scripts.backfill_last_active_at import backfill as backfill_last_active_at
from scripts.clear_email_derived_names import clear_email_derived_names
from scripts.provision_daily_briefings import rollout as provision_daily_briefings

#: Order matters: activity is backfilled before dormancy reads it.
#: A migration reads only the fields it rewrites, never a whole old row.
POST_DEPLOY_STEPS: tuple[tuple[str, Callable[..., Awaitable[object]]], ...] = (
    ("backfill_last_active_at", backfill_last_active_at),
    ("provision_daily_briefings", provision_daily_briefings),
    ("clear_email_derived_names", clear_email_derived_names),
)


def _waiting() -> None:
    print("  another runner is applying the release, waiting")


async def run_post_deploy(apply: bool) -> list[str]:
    """Run every step not yet applied, in order; return the names this run applied."""
    if not apply:
        done = await applied_steps()
        pending = [(name, step) for name, step in POST_DEPLOY_STEPS if name not in done]
        print(f"[DRY RUN] pending steps: {[name for name, _ in pending]}")
        for _, step in pending:
            await step(apply=False)
        return []
    applied: list[str] = []
    async with release_lock(on_wait=_waiting):
        done = await applied_steps()
        pending = [(name, step) for name, step in POST_DEPLOY_STEPS if name not in done]
        print(f"[APPLY] pending steps: {[name for name, _ in pending]}")
        for name, step in pending:
            await step(apply=True)
            await mark_applied(name)
            applied.append(name)
            print(f"  {name}: applied")
    return applied


async def release(apply: bool) -> list[str]:
    """Run the release with the workflow scheduler's ARQ pool open, so a workflow a step arms is queued now."""
    await workflow_scheduler.initialize()
    try:
        return await run_post_deploy(apply)
    finally:
        await workflow_scheduler.close()


if __name__ == "__main__":
    asyncio.run(run_with_postgres(release(apply=apply_requested(__doc__))))
