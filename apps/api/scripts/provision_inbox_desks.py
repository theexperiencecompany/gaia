#!/usr/bin/env python3
"""One-time backfill: open a standing todo for every paying user who predates it.

--todo inbox-desk (the default) covers paying users with Gmail; --todo day-review covers
every paying user. New users get both when they start a plan.

Run from the api directory (or /app inside the container):

    python scripts/provision_inbox_desks.py --dry-run
    python scripts/provision_inbox_desks.py --execute
    python scripts/provision_inbox_desks.py --todo day-review --execute

Flags:
--todo     Which standing todo to open.
--dry-run  Report how many users would get one. Default.
--execute  Open the todos. Required to write anything.

Safely re-runnable: provisioning skips a user whose todo is open, or who stopped their desk.
"""

import argparse
import asyncio
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
import sys

# Ensure app is on path
sys.path.insert(0, str(Path(__file__).parent.parent))

from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.core.provider_registration import boot_process
from app.db.postgresql import close_postgresql_db, init_postgresql_engine
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.services.todos.day_review import provision_day_review
from app.services.todos.inbox_desk import provision_inbox_desk
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context


class StandingTodo(StrEnum):
    INBOX_DESK = "inbox-desk"
    DAY_REVIEW = "day-review"


@dataclass
class BackfillResult:
    dry_run: bool
    user_ids: list[str]
    #: user_id -> the error that stopped their desk; a re-run retries them.
    failures: dict[str, str] = field(default_factory=dict)


async def _owed(todo: StandingTodo) -> list[str]:
    paying = list(await subscription_repository.active_user_ids())
    if todo is StandingTodo.DAY_REVIEW:
        return paying
    gmail_users = set(
        await user_integration_repository.user_ids_with_integration(GMAIL_INTEGRATION_ID)
    )
    return [user_id for user_id in paying if user_id in gmail_users]


async def run_backfill(
    *, dry_run: bool, todo: StandingTodo = StandingTodo.INBOX_DESK
) -> BackfillResult:
    paying = await _owed(todo)
    result = BackfillResult(dry_run=dry_run, user_ids=paying)
    if dry_run:
        return result

    # No app lifespan here: capture this loop and register the providers is_paid, the todo store and capture() read.
    boot_process()
    for user_id in paying:
        try:
            # A script is an entry point: each desk's provisioning reports through capture().
            with analytics_context(worker_context(Trigger.SYSTEM)):
                if todo is StandingTodo.DAY_REVIEW:
                    await provision_day_review(user_id)
                else:
                    await provision_inbox_desk(user_id)
        except Exception as e:
            # One user's failure must not end the run for everyone behind them; it is
            # reported, and a re-run retries them.
            result.failures[user_id] = f"{type(e).__name__}: {e}"
    return result


def _render(result: BackfillResult) -> None:
    mode = "DRY RUN, nothing was written" if result.dry_run else "EXECUTED"
    print(f"\n{mode}")
    print(f"paying users owed one:    {len(result.user_ids)}")
    if result.dry_run:
        return
    print(f"provisioned:              {len(result.user_ids) - len(result.failures)}")
    if result.failures:
        print(f"failed (re-run retries):  {len(result.failures)}")
        for user_id, error in result.failures.items():
            print(f"  {user_id}: {error}")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    # Mutually exclusive so an ambiguous invocation fails loud instead of guessing.
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--execute", action="store_true", help="open the todos")
    mode.add_argument("--dry-run", action="store_true", help="preview only (default)")
    parser.add_argument(
        "--todo",
        type=StandingTodo,
        choices=list(StandingTodo),
        default=StandingTodo.INBOX_DESK,
        help="which standing todo to open",
    )
    args = parser.parse_args()

    init_postgresql_engine()
    try:
        result = await run_backfill(dry_run=not args.execute, todo=args.todo)
    finally:
        await close_postgresql_db()
    _render(result)

    if not args.execute:
        print("\nRe-run with --execute to open them.")


if __name__ == "__main__":
    asyncio.run(main())
