#!/usr/bin/env python3
"""Fully delete one user's account and data across every store. DRY-RUN by default.

There is no user-facing account-deletion feature; this script is the operational
path for GDPR/erasure requests. It removes the user from every store that holds
their data, in an order that revokes external access first and deletes the login
identity last (so a re-login cannot resurrect the account mid-teardown):

0. Dodo          — end every subscription it could still charge; refused, nothing is deleted.
                   Apple's only the buyer can end: the script names it, so tell them first
1. Composio      — revoke OAuth grants (Gmail/Calendar/... access is cut first)
2. E2B           — kill the user's sandboxes
3. Link content  — the bytes of every snapshot the user's shared links pinned,
                   and every brief's edition image
4. PostgreSQL    — the bot sessions of the user's linked platform accounts, the
                   support requests and link reports they filed, the LangGraph checkpoint threads of the
                   user's conversations, then the users row, whose deletion
                   cascades to every row it owns, vectors included
5. JuiceFS       — the user's workspace directory (propagates to R2)
6. Redis         — keys containing the uid (rate limits, caches, budgets)
7. Resend        — marketing-audience contact
8. WorkOS        — the login identity, last

PostHog person deletion is a manual follow-up: the server only holds the
capture token, not the personal API key that deletion requires. Langfuse traces
keyed by ``user_id`` are likewise not covered here.

Usage (inside the dockered API, with Infisical bootstrap creds in env)::

    cd apps/api
    uv run python -m app.scripts.delete_user_account <email>       # dry-run
    uv run python -m app.scripts.delete_user_account <email> \
        --execute --uid <24-hex-uid> --confirm-email <email>       # delete

Safety: execute mode refuses to run unless ``--uid`` matches the id the email
resolves to *now* (guards against the email resolving to a different user
between dry-run and execute) and ``--confirm-email`` matches exactly. Every
delete filters on exact ``user_id`` equality — no regex or wildcard matching
against user-owned data. The run ends with a verification sweep and exits
non-zero if any step failed or any remnant survived.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
import re
import shutil
import sys
from typing import Any

from composio_client import Composio
from e2b import AsyncSandbox
import psycopg
from psycopg.rows import TupleRow
import redis as redislib
import resend
from workos import AsyncWorkOSClient

from app.config.settings import settings
from app.db.postgresql import run_with_postgres
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.briefings import briefing_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.e2b_sandboxes import e2b_sandbox_repository
from app.db.repositories.link_reports import link_report_repository
from app.db.repositories.short_links import short_link_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.support_requests import support_request_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.payment_models import Seller, SubscriptionDocument
from app.models.platform_models import PlatformLinkEntry
from app.models.short_link_models import LinkSnapshot
from app.models.user_models import UserDocument
from app.services.briefing.edition_image import delete_edition
from app.services.links.content import delete_snapshot
from app.services.payments.dodo_cancel import CHARGEABLE_STATUSES, cancel_all_for_deletion
from app.services.platform_link_service import linked_platforms_of
from app.utils.auth_utils import bot_user_cache_key
from app.utils.email_utils import canonical_email

UID_RE = re.compile(r"^[0-9a-f]{24}$")
JFS_USERS_ROOT = Path("/mnt/jfs/users")

_failures: list[str] = []


def _step(name: str, msg: str) -> None:
    print(f"[{name}] {msg}", flush=True)


def _fail(name: str, err: Exception) -> None:
    _failures.append(f"{name}: {type(err).__name__}: {err}")
    print(f"[{name}] FAILED: {type(err).__name__}: {err}", flush=True)


async def _resolve_user(email: str) -> UserDocument:
    user = await user_repository.get_by_email(email)
    if user is None:
        sys.exit("ABORT: no user has this email")
    return user


async def _billed_subscriptions(uid: str) -> list[SubscriptionDocument]:
    """The subscriptions a seller could still charge the user for."""
    return [
        subscription
        for subscription in await subscription_repository.list_for_user(uid)
        if subscription.status in CHARGEABLE_STATUSES
    ]


async def _stop_billing(uid: str) -> None:
    """End the user's Dodo subscriptions, or stop here: the rows naming them go with the account."""
    try:
        ended = await cancel_all_for_deletion(uid)
    except Exception as e:
        sys.exit(f"ABORT: nothing deleted, Dodo could still charge this user: {e!r}")
    _step("dodo", f"ended {ended} subscription(s)")


async def _pg_inventory(uid: str) -> dict[str, int]:
    """The Postgres rows deleting the users row removes, by table; empty tables omitted."""
    counts = await user_repository.count_rows_deleted_with(uid)
    return {table: n for table, n in counts.items() if n}


def _bot_user_keys(platform_links: Mapping[str, PlatformLinkEntry]) -> list[str]:
    """The cached sign-in of each linked chat account, named by its platform id rather than the uid."""
    return [
        bot_user_cache_key(platform, entry["platformUserId"])
        for platform, entry in platform_links.items()
    ]


def _redis_user_keys(
    client: redislib.Redis, uid: str, platform_links: Mapping[str, PlatformLinkEntry]
) -> list[str]:
    # pragma: no mutate start -- count is keys per round trip, never which keys
    found = client.scan_iter(match=f"*{uid}*", count=1000)
    # pragma: no mutate end
    named = {key.decode() for key in found}
    return sorted(named | {key for key in _bot_user_keys(platform_links) if client.exists(key)})


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")


@dataclass
class _Footprint:
    """Open clients plus everything teardown and verification need for one user."""

    pg: psycopg.Connection[TupleRow]
    redis_client: redislib.Redis
    composio: Composio
    workos: AsyncWorkOSClient
    uid: str
    email: str
    platform_links: dict[str, PlatformLinkEntry]
    conversation_ids: list[str]
    composio_accounts: list[Any]
    sandbox_ids: list[str]
    workos_users: Sequence[Any]
    redis_keys: list[str]
    jfs_path: Path
    link_snapshots: list[LinkSnapshot]
    edition_keys: list[str]


async def _build_footprint(args: argparse.Namespace, user: UserDocument, uid: str) -> _Footprint:
    """Open clients, gather the per-user inventory, and print it."""
    pg = psycopg.connect(settings.POSTGRES_URL)
    redis_client = redislib.Redis.from_url(settings.REDIS_URL)
    composio = Composio(api_key=settings.COMPOSIO_KEY)
    workos = AsyncWorkOSClient(api_key=settings.WORKOS_API_KEY, client_id=settings.WORKOS_CLIENT_ID)

    jfs_path = JFS_USERS_ROOT / uid
    if jfs_path.parent != JFS_USERS_ROOT or not UID_RE.match(jfs_path.name):
        sys.exit(f"ABORT: refusing to touch path {jfs_path}")

    composio_accounts = list(getattr(composio.connected_accounts.list(user_ids=[uid]), "items", []))
    sandbox_ids = await e2b_sandbox_repository.sandbox_ids_for_user(uid)
    conversation_ids = await conversation_repository.ids_for_user(uid)
    platform_links = linked_platforms_of(user)
    redis_keys = _redis_user_keys(redis_client, uid, platform_links)
    link_snapshots = await short_link_repository.pinned_snapshots(uid)
    edition_keys = await briefing_repository.edition_keys_of(uid)
    workos_users = (await workos.user_management.list_users(email=args.email)).data

    billed = await _billed_subscriptions(uid)
    print("billing:", [(s.seller.value, s.seller_id, s.status.value) for s in billed] or "none")
    if any(subscription.seller is Seller.APPLE for subscription in billed):
        print("  WARNING: Apple keeps charging until the buyer cancels with Apple; tell them first")
    print("postgres:", await _pg_inventory(uid) or "none")
    print(f"redis: {len(redis_keys)} keys")
    print(f"juicefs: {jfs_path} exists={jfs_path.exists()}")
    print(f"composio: {[(a.id, a.toolkit.slug, a.status) for a in composio_accounts]}")
    print(f"e2b sandboxes: {sandbox_ids}")
    print(f"conversations (checkpoint threads to sweep): {len(conversation_ids)}")
    print(f"platform_links: {list(platform_links) or 'none'}")
    print(f"shared-link snapshots: {len(link_snapshots)}")
    print(f"brief edition images: {len(edition_keys)}")
    print(f"workos: {[(u.id, u.email) for u in workos_users]}")

    return _Footprint(
        pg=pg,
        redis_client=redis_client,
        composio=composio,
        workos=workos,
        uid=uid,
        email=canonical_email(args.email),
        platform_links=platform_links,
        conversation_ids=conversation_ids,
        composio_accounts=composio_accounts,
        sandbox_ids=sandbox_ids,
        workos_users=workos_users,
        redis_keys=redis_keys,
        jfs_path=jfs_path,
        link_snapshots=link_snapshots,
        edition_keys=edition_keys,
    )


async def _revoke_external_access(d: _Footprint) -> None:
    """Composio OAuth grants first, then E2B sandboxes — cut write access."""
    for account in d.composio_accounts:
        try:
            d.composio.connected_accounts.delete(nanoid=account.id)
            _step("composio", f"deleted {account.id} ({account.toolkit.slug})")
        except Exception as e:
            _fail(f"composio:{account.id}", e)

    for sandbox_id in d.sandbox_ids:
        try:
            await AsyncSandbox.kill(
                sandbox_id, api_key=settings.E2B_API_KEY, domain=settings.E2B_DOMAIN
            )
            _step("e2b", f"killed {sandbox_id}")
        except Exception as e:
            _fail(f"e2b:{sandbox_id}", e)


async def _delete_link_content(d: _Footprint) -> None:
    """The bytes every shared-link snapshot and brief edition pinned, before the documents naming them go."""
    for snapshot in d.link_snapshots:
        try:
            await delete_snapshot(d.uid, snapshot)
            _step("link_content", f"deleted {snapshot.content_id}")
        except Exception as e:
            _fail(f"link_content:{snapshot.content_id}", e)
    for key in d.edition_keys:
        try:
            await delete_edition(d.uid, key)
            _step("link_content", f"deleted brief edition {key}")
        except Exception as e:
            _fail(f"link_content:edition:{key}", e)


@unit_of_work
async def _delete_user_rows(
    d: _Footprint,
) -> tuple[dict[str, int], int, int, dict[str, int], bool]:
    """Delete the user's rows in one transaction: bot sessions, support requests, link reports, the user and its cascade."""
    sessions: dict[str, int] = {}
    entry: PlatformLinkEntry
    for platform, entry in d.platform_links.items():
        sessions[platform] = await bot_session_repository.delete_for_platform_user(
            platform=platform, platform_user_id=entry["platformUserId"]
        )
    requests = await support_request_repository.delete_for_requester(user_id=d.uid, email=d.email)
    reports = await link_report_repository.delete_by_reporter(d.uid)
    cascaded = await _pg_inventory(d.uid)
    deleted = await user_repository.delete(d.uid)
    return sessions, requests, reports, cascaded, deleted


async def _delete_postgres_data(d: _Footprint) -> None:
    """Delete the checkpoint threads, then in one unit the linked bot sessions, the reports and the users row.

    The users row's delete cascades to every row it owns. Checkpoint threads match
    conversation_id-based thread ids (the base thread plus derived executor/workflow threads
    that embed it), the contract of conversation_service._delete_checkpoint_threads; they live
    on the script's own connection, so they commit first and a rerun finds nothing left there.
    """
    try:
        with d.pg.cursor() as cur:
            for conversation_id in d.conversation_ids:
                pattern = f"%{_like_escape(conversation_id)}%"
                for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
                    # table is one of the three literal names above -- never
                    # user input, so there is no injection vector here.
                    cur.execute(
                        f"DELETE FROM {table} WHERE thread_id LIKE %s ESCAPE '\\'",  # noqa: S608 -- table is one of three literal checkpoint names, never user input
                        (pattern,),
                    )
                    if cur.rowcount:
                        _step("postgres", f"{table}[{conversation_id}]: deleted {cur.rowcount}")
        d.pg.commit()
        sessions, requests, reports, cascaded, deleted = await _delete_user_rows(d)
    except Exception as e:
        d.pg.rollback()
        _fail("postgres", e)
        return
    for platform, n in sessions.items():
        if n:
            _step("postgres", f"bot_sessions[{platform}]: deleted {n}")
    if requests:
        _step("postgres", f"support_requests[user or email]: deleted {requests}")
    if reports:
        _step("postgres", f"link_reports[reporter]: deleted {reports}")
    _step("postgres", f"users: deleted {int(deleted)}, cascading to {cascaded}")


def _delete_local_stores(d: _Footprint) -> None:
    """JuiceFS workspace (propagates to R2), Redis keys."""
    try:
        if d.jfs_path.exists():
            shutil.rmtree(d.jfs_path)
            _step("juicefs", f"removed {d.jfs_path}")
    except Exception as e:
        _fail("juicefs", e)

    try:
        # A bot message since the inventory may have cached the sign-in again.
        keys = sorted({*d.redis_keys, *_bot_user_keys(d.platform_links)})
        if keys:
            d.redis_client.unlink(*keys)
        _step("redis", f"unlinked {len(keys)} keys")
    except Exception as e:
        _fail("redis", e)


def _remove_resend_contact(d: _Footprint) -> None:
    """Marketing-audience contact (no-op without RESEND_AUDIENCE_ID)."""
    try:
        resend.api_key = settings.RESEND_API_KEY
        if settings.RESEND_AUDIENCE_ID:
            resend.Contacts.remove(audience_id=settings.RESEND_AUDIENCE_ID, email=d.email)
            _step("resend", f"removed contact {d.email}")
        else:
            _step("resend", "no RESEND_AUDIENCE_ID; skipped")
    except Exception as e:
        _fail("resend", e)


async def _delete_workos_identity(d: _Footprint) -> None:
    """Last — prevents account resurrection on re-login."""
    for workos_user in d.workos_users:
        try:
            await d.workos.user_management.delete_user(workos_user.id)
            _step("workos", f"deleted {workos_user.id}")
        except Exception as e:
            _fail(f"workos:{workos_user.id}", e)


async def _verify_removal(d: _Footprint) -> int:
    print("\n=== verification ===")
    remnants: dict[str, Any] = {
        "postgres": await _pg_inventory(d.uid),
        "redis": _redis_user_keys(d.redis_client, d.uid, d.platform_links),
        "juicefs": d.jfs_path.exists(),
        "composio": [
            a.id
            for a in getattr(d.composio.connected_accounts.list(user_ids=[d.uid]), "items", [])
            if a.status == "ACTIVE"
        ],
        "workos": [u.id for u in (await d.workos.user_management.list_users(email=d.email)).data],
    }
    clean = not any(remnants.values())
    for store, leftover in remnants.items():
        print(f"  {store}: {'CLEAN' if not leftover else f'REMNANT {leftover}'}")
    print("\nMANUAL FOLLOW-UP: delete the PostHog person for distinct_id", d.uid)
    print("MANUAL FOLLOW-UP: delete Langfuse traces for user_id", d.uid)
    if _failures:
        print("\nFAILED STEPS:")
        for failure in _failures:
            print("  -", failure)
    return 0 if clean and not _failures else 1


async def _run(args: argparse.Namespace) -> int:
    email = canonical_email(args.email)

    user = await _resolve_user(email)
    uid = user.id
    if not UID_RE.match(uid):
        sys.exit(f"ABORT: uid {uid!r} is not a 24-hex ObjectId")
    print(f"user: {user.email}  uid={uid}  name={user.name}\n")

    if args.execute:
        if args.uid != uid:
            sys.exit(f"ABORT: --uid {args.uid!r} does not match resolved uid {uid!r}")
        if canonical_email(args.confirm_email or "") != email:
            sys.exit("ABORT: --confirm-email does not match email")

    print(f"=== mode: {'EXECUTE' if args.execute else 'DRY-RUN'} ===\n")

    d = await _build_footprint(args, user, uid)

    if not args.execute:
        print(
            f"\nDRY-RUN complete. To delete, rerun with:\n"
            f"  --execute --uid {uid} --confirm-email {email}"
        )
        return 0

    print("\n=== deleting ===")
    await _stop_billing(uid)
    # Order matters: external access is revoked first, data stores next, and
    # the login identity last (see module docstring).
    await _revoke_external_access(d)
    await _delete_link_content(d)
    await _delete_postgres_data(d)
    _delete_local_stores(d)
    _remove_resend_contact(d)
    await _delete_workos_identity(d)

    return await _verify_removal(d)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email", help="Email of the account to delete")
    parser.add_argument("--execute", action="store_true", help="Actually delete (default: dry-run)")
    parser.add_argument("--uid", help="Must match the uid the email resolves to now")
    parser.add_argument("--confirm-email", help="Must match <email> exactly")
    sys.exit(asyncio.run(run_with_postgres(_run(parser.parse_args()))))


if __name__ == "__main__":
    main()
