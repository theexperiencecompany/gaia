#!/usr/bin/env python3
"""Erase one user's account now, skipping the 14 days a user gets. DRY-RUN by default.

The operator's way to answer an erasure request that did not come through Settings. It runs the
same erasure as the hourly job (app/services/account_deletion/erase.py): every store, the
Postgres rows last, one anonymous summary row kept.

Usage (inside the dockered API, with Infisical bootstrap creds in env)::

    cd apps/api
    uv run python -m app.scripts.delete_user_account <email>       # dry-run
    uv run python -m app.scripts.delete_user_account <email> \
        --execute --uid <24-hex-uid> --confirm-email <email>       # delete

Safety: execute mode refuses to run unless --uid matches the id the email resolves to now
(guards against the email resolving to a different user between dry-run and execute) and
--confirm-email matches exactly. Exits non-zero when a step failed; run it again to finish,
every step is safe to repeat.
"""

import argparse
import asyncio
import sys

from sqlalchemy.engine import make_url

from app.config.settings import settings
from app.core.provider_registration import boot_process
from app.db.postgresql import run_with_postgres
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.e2b_sandboxes import e2b_sandbox_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.users import user_repository
from app.models.user_models import UserDocument
from app.services.account_deletion.billing import apple_still_charges
from app.services.account_deletion.erase import (
    BILLING_STEP,
    STEPS,
    ErasureIncompleteError,
    erase_account,
)
from app.services.payments.dodo_cancel import CHARGEABLE_STATUSES
from app.services.platform_link_service import linked_platforms_of
from app.utils.email_utils import canonical_email


async def _resolve_user(email: str) -> UserDocument:
    user = await user_repository.get_by_email(email)
    if user is None:
        sys.exit("ABORT: no user has this email")
    return user


async def rows_to_delete(user_id: str) -> dict[str, int]:
    """The Postgres rows deleting the users row removes, by table; empty tables omitted."""
    counts = await user_repository.count_rows_deleted_with(user_id)
    return {table: n for table, n in counts.items() if n}


async def _print_inventory(user: UserDocument) -> None:
    billed = [
        subscription
        for subscription in await subscription_repository.list_for_user(user.id)
        if subscription.status in CHARGEABLE_STATUSES
    ]
    print(f"billing: {[(s.seller.value, s.seller_id, s.status.value) for s in billed] or 'none'}")
    if await apple_still_charges(user.id):
        print("  WARNING: Apple keeps charging until the buyer cancels with Apple; tell them first")
    print("postgres:", await rows_to_delete(user.id) or "none")
    print(f"conversations: {len(await conversation_repository.ids_for_user(user.id))}")
    print(f"e2b sandboxes: {await e2b_sandbox_repository.sandbox_ids_for_user(user.id)}")
    print(f"chat accounts: {list(linked_platforms_of(user)) or 'none'}")
    print(f"steps: {BILLING_STEP}, {', '.join(step.name for step in STEPS)}, postgres")


async def _run(args: argparse.Namespace) -> int:
    email = canonical_email(args.email)
    user = await _resolve_user(email)
    target = make_url(settings.POSTGRES_URL)
    print(f"database: {target.host}/{target.database}")
    print(f"user: {user.email}  uid={user.id}  name={user.name}\n")
    if args.execute:
        if args.uid != user.id:
            sys.exit(f"ABORT: --uid {args.uid!r} does not match resolved uid {user.id!r}")
        if canonical_email(args.confirm_email or "") != email:
            sys.exit("ABORT: --confirm-email does not match email")
    print(f"=== mode: {'EXECUTE' if args.execute else 'DRY-RUN'} ===\n")
    await _print_inventory(user)
    if not args.execute:
        print(
            f"\nDRY-RUN complete. To delete, rerun with:\n"
            f"  --execute --uid {user.id} --confirm-email {email}"
        )
        return 0
    boot_process()
    try:
        await erase_account(user)
    except ErasureIncompleteError as incomplete:
        print("\nFAILED STEPS (the account is still there; run this again):")
        for step, error in incomplete.failures.items():
            print(f"  - {step}: {type(error).__name__}: {error}")
        return 1
    left = await rows_to_delete(user.id)
    print(f"\nerased; postgres rows left: {left or 'none'}")
    return 1 if left else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email", help="Email of the account to delete")
    parser.add_argument("--execute", action="store_true", help="Actually delete (default: dry-run)")
    parser.add_argument("--uid", help="Must match the uid the email resolves to now")
    parser.add_argument("--confirm-email", help="Must match <email> exactly")
    sys.exit(asyncio.run(run_with_postgres(_run(parser.parse_args()))))


if __name__ == "__main__":
    main()
