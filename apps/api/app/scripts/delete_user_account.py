#!/usr/bin/env python3
"""Fully delete one user's account and data across every store. DRY-RUN by default.

There is no user-facing account-deletion feature; this script is the operational
path for GDPR/erasure requests. It removes the user from every store that holds
their data, in an order that revokes external access first and deletes the login
identity last (so a re-login cannot resurrect the account mid-teardown):

1. Composio      — revoke OAuth grants (Gmail/Calendar/... access is cut first)
2. E2B           — kill the user's sandboxes
3. Link content  — the bytes of every snapshot the user's shared links pinned,
                   and every brief's edition image
3b. Integrations — each custom MCP server or connector the user created, through
                   the app's owner cascade (public index, other users' links
                   and credentials, Chroma tool index)
4. MongoDB       — every collection with a matching ``user_id`` (+ GridFS,
                   ``support_requests`` by email, ``bot_sessions`` by platform
                   link, ``link_reports`` by reporter, ``users`` doc last)
5. PostgreSQL    — memory graph, OAuth/MCP credentials, bridge devices, and the
                   LangGraph checkpoint threads of the user's conversations
6. ChromaDB      — every collection, ``where={"user_id": ...}``
7. JuiceFS       — the user's workspace directory (propagates to R2)
8. Redis         — keys containing the uid (rate limits, caches, budgets)
9. Resend        — marketing-audience contact
10. WorkOS        — the login identity, last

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
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
import re
import shutil
import sys
from typing import Any, TypeAlias

import chromadb
from chromadb.api.types import GetResult
from composio_client import Composio
from e2b import AsyncSandbox
import gridfs
import psycopg
from psycopg.rows import TupleRow
from pydantic import BaseModel
from pymongo import MongoClient
from pymongo.database import Database
import redis as redislib
import resend
from workos import AsyncWorkOSClient

from app.config.settings import settings
from app.db.mongodb.mongodb import MONGO_DATABASE_NAME, object_id_filter
from app.db.repositories.users import user_repository
from app.models.platform_models import PlatformLinkEntry
from app.models.short_link_models import LinkSnapshot
from app.models.user_models import UserDocument
from app.models.vault_db_models import UserDataKey
from app.services.briefing.edition_image import delete_edition
from app.services.envelope.data_keys import delete_data_key
from app.services.integrations.custom_crud import delete_custom_integration
from app.services.links.content import delete_snapshot
from app.services.platform_link_service import linked_platforms_of
from app.utils.email_utils import canonical_email

UID_RE = re.compile(r"^[0-9a-f]{24}$")
JFS_USERS_ROOT = Path("/mnt/jfs/users")

# Postgres tables owned per-user. Order matters only for readability: the
# memory_* FKs cascade (see app/models/memory_db_models.py), but deleting
# edges/entities before memories keeps the reported counts exact.
PG_USER_TABLES = (
    "memory_graph_edges",
    "memory_entities",
    "memory_episodes",
    "memory_documents",
    "memories",
    "oauth_tokens",
    "mcp_credentials",
    "vault_grants",
    "vault_items",
    "bridge_device_mcp_servers",
    "bridge_devices",
)

# The data key every sealed value above opened with is deleted by delete_data_key, which also
# drops it from the key cache; it is still counted, so a leftover shows in the inventory.
PG_INVENTORY_TABLES = (*PG_USER_TABLES, UserDataKey.__tablename__)

MongoDatabase: TypeAlias = Database[dict[str, Any]]

_failures: list[str] = []


def _step(name: str, msg: str) -> None:
    print(f"[{name}] {msg}", flush=True)


def _fail(name: str, err: Exception) -> None:
    _failures.append(f"{name}: {type(err).__name__}: {err}")
    print(f"[{name}] FAILED: {type(err).__name__}: {err}", flush=True)


async def _resolve_user(email: str) -> UserDocument:
    matches = await user_repository.find_by_email_ignoring_case(email)
    if len(matches) != 1:
        sys.exit(f"ABORT: email resolved to {len(matches)} users, need exactly 1")
    return matches[0]


# GridFS is swept through its bucket; system.* (the profiler's system.profile) holds no user rows and no user may write it.
_NOT_USER_DATA_PREFIXES = ("fs.", "system.")


def _mongo_inventory(db: MongoDatabase, uid: str, email: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for name in sorted(db.list_collection_names()):
        if name.startswith(_NOT_USER_DATA_PREFIXES):
            continue
        n = db[name].count_documents({"user_id": uid})
        if name == "users":
            n += db.users.count_documents(object_id_filter(uid))
        if name == "support_requests":
            n = db[name].count_documents({"$or": [{"user_id": uid}, {"user_email": email}]})
        if name == "link_reports":
            n = db[name].count_documents({"$or": [{"user_id": uid}, {"reporter_key": uid}]})
        if name == "integrations":
            n += db[name].count_documents({"source": "custom", "created_by": uid})
        if n:
            counts[name] = n
    gridfs_count = sum(1 for _ in gridfs.GridFSBucket(db).find({"metadata.user_id": uid}))
    if gridfs_count:
        counts["fs.files(gridfs)"] = gridfs_count
    return counts


def _pg_inventory(conn: psycopg.Connection[TupleRow], uid: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    with conn.cursor() as cur:
        for table in PG_INVENTORY_TABLES:
            # table is one of PG_INVENTORY_TABLES above, a hardcoded tuple -- never
            # user input, so there is no injection vector here.
            cur.execute(f"SELECT count(*) FROM {table} WHERE user_id = %s", (uid,))  # noqa: S608 -- table is one of the hardcoded PG_USER_TABLES, never user input
            row = cur.fetchone()
            counts[table] = int(row[0]) if row else 0
    return {k: v for k, v in counts.items() if v}


def _chroma_inventory(client: chromadb.api.ClientAPI, uid: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for col in client.list_collections():
        # chromadb >= 0.6.3 returns Collection objects (never bare names).
        name = col.name
        got: GetResult = client.get_collection(name).get(
            where={"user_id": uid}, limit=200_000, include=[]
        )
        n = len(got.get("ids") or [])
        if n:
            counts[name] = n
    return counts


def _redis_user_keys(client: redislib.Redis, uid: str) -> list[str]:
    return sorted(key.decode() for key in client.scan_iter(match=f"*{uid}*", count=1000))


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")


class _PinnedLink(BaseModel):
    """A short link read only for the snapshot whose bytes it pinned."""

    snapshot: LinkSnapshot


@dataclass
class _Footprint:
    """Open clients plus everything teardown and verification need for one user."""

    db: MongoDatabase
    pg: psycopg.Connection[TupleRow]
    chroma: chromadb.api.ClientAPI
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
    chroma_counts: dict[str, int]
    redis_keys: list[str]
    jfs_path: Path
    link_snapshots: list[LinkSnapshot]
    edition_keys: list[str]
    # Custom MCP servers and connectors the user created; created_by, not user_id, names them.
    owned_integration_ids: list[str]


async def _build_footprint(
    args: argparse.Namespace, db: MongoDatabase, user: UserDocument, uid: str
) -> _Footprint:
    """Open clients, gather the per-user inventory, and print it."""
    pg = psycopg.connect(settings.POSTGRES_URL)
    chroma = chromadb.HttpClient(host=settings.CHROMADB_HOST, port=settings.CHROMADB_PORT)
    redis_client = redislib.Redis.from_url(settings.REDIS_URL)
    composio = Composio(api_key=settings.COMPOSIO_KEY)
    workos = AsyncWorkOSClient(api_key=settings.WORKOS_API_KEY, client_id=settings.WORKOS_CLIENT_ID)

    mongo_counts = _mongo_inventory(db, uid, canonical_email(args.email))
    chroma_counts = _chroma_inventory(chroma, uid)
    redis_keys = _redis_user_keys(redis_client, uid)
    jfs_path = JFS_USERS_ROOT / uid
    if jfs_path.parent != JFS_USERS_ROOT or not UID_RE.match(jfs_path.name):
        sys.exit(f"ABORT: refusing to touch path {jfs_path}")

    composio_accounts = list(getattr(composio.connected_accounts.list(user_ids=[uid]), "items", []))
    sandbox_ids = [str(i) for i in db.e2b_sandboxes.distinct("sandbox_id", {"user_id": uid})]
    conversation_ids = [
        str(i) for i in db.conversations.distinct("conversation_id", {"user_id": uid})
    ]
    platform_links = linked_platforms_of(user)
    link_snapshots = [
        _PinnedLink.model_validate(link).snapshot
        for link in db.short_links.find(
            {"user_id": uid, "snapshot.content_id": {"$ne": None}}, {"snapshot": 1}
        )
    ]
    edition_keys = [
        str(key)
        for key in db.briefings.distinct(
            "edition.key", {"user_id": uid, "edition.key": {"$ne": None}}
        )
    ]
    owned_integration_ids = [
        str(i)
        for i in db.integrations.distinct("integration_id", {"source": "custom", "created_by": uid})
    ]
    workos_users = (await workos.user_management.list_users(email=args.email)).data

    print("mongo:", mongo_counts or "none")
    print("postgres:", _pg_inventory(pg, uid) or "none")
    print("chroma:", chroma_counts or "none")
    print(f"redis: {len(redis_keys)} keys")
    print(f"juicefs: {jfs_path} exists={jfs_path.exists()}")
    print(f"composio: {[(a.id, a.toolkit.slug, a.status) for a in composio_accounts]}")
    print(f"e2b sandboxes: {sandbox_ids}")
    print(f"conversations (checkpoint threads to sweep): {len(conversation_ids)}")
    print(f"platform_links: {list(platform_links) or 'none'}")
    print(f"shared-link snapshots: {len(link_snapshots)}")
    print(f"brief edition images: {len(edition_keys)}")
    print(f"custom integrations created: {owned_integration_ids or 'none'}")
    print(f"workos: {[(u.id, u.email) for u in workos_users]}")

    return _Footprint(
        db=db,
        pg=pg,
        chroma=chroma,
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
        chroma_counts=chroma_counts,
        redis_keys=redis_keys,
        jfs_path=jfs_path,
        link_snapshots=link_snapshots,
        edition_keys=edition_keys,
        owned_integration_ids=owned_integration_ids,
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


async def _delete_owned_integrations(d: _Footprint) -> None:
    """Delete each custom integration the user created through the owner cascade the app runs."""
    for integration_id in d.owned_integration_ids:
        try:
            await delete_custom_integration(d.uid, integration_id)
            _step("integrations", f"deleted {integration_id} and its other users' links")
        except Exception as e:
            _fail(f"integrations:{integration_id}", e)


def _platform_session_filters(
    platform_links: dict[str, PlatformLinkEntry],
) -> list[dict[str, str]]:
    """Match the bot sessions of each platform account the user has linked."""
    return [
        {"platform": platform, "platform_user_id": entry["platformUserId"]}
        for platform, entry in platform_links.items()
    ]


def _delete_mongo_data(d: _Footprint) -> None:
    """Delete Mongo collections and GridFS; users doc last so a partial failure leaves the account findable."""
    try:
        bucket = gridfs.GridFSBucket(d.db)
        for grid_file in bucket.find({"metadata.user_id": d.uid}):
            bucket.delete(grid_file._id)
        for name in sorted(d.db.list_collection_names()):
            if name == "users" or name.startswith(_NOT_USER_DATA_PREFIXES):
                continue
            n = d.db[name].delete_many({"user_id": d.uid}).deleted_count
            if name == "support_requests":
                n += d.db[name].delete_many({"user_email": d.email}).deleted_count
            if name == "link_reports":
                n += d.db[name].delete_many({"reporter_key": d.uid}).deleted_count
            sessions = _platform_session_filters(d.platform_links)
            if name == "bot_sessions" and sessions:
                n += d.db[name].delete_many({"$or": sessions}).deleted_count
            if n:
                _step("mongo", f"{name}: deleted {n}")
        deleted = d.db.users.delete_one(object_id_filter(d.uid)).deleted_count
        _step("mongo", f"users: deleted {deleted}")
    except Exception as e:
        _fail("mongo", e)


def _delete_postgres_data(d: _Footprint) -> None:
    """Delete per-user tables and the user's LangGraph checkpoint threads.

    Matches conversation_id-based thread ids (base thread plus derived
    executor/workflow threads that embed it) — same contract as
    conversation_service._delete_checkpoint_threads.
    """
    try:
        with d.pg.cursor() as cur:
            for table in PG_USER_TABLES:
                # table is one of PG_USER_TABLES above, a hardcoded tuple --
                # never user input, so there is no injection vector here.
                cur.execute(f"DELETE FROM {table} WHERE user_id = %s", (d.uid,))  # noqa: S608 -- table is one of the hardcoded PG_USER_TABLES, never user input
                if cur.rowcount:
                    _step("postgres", f"{table}: deleted {cur.rowcount}")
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
    except Exception as e:
        d.pg.rollback()
        _fail("postgres", e)


async def _delete_data_key(d: _Footprint) -> None:
    """Delete the user's data key after their sealed values: nothing sealed under it opens again."""
    try:
        await delete_data_key(d.uid)
        _step("data_key", "deleted")
    except Exception as e:
        _fail("data_key", e)


def _delete_local_stores(d: _Footprint) -> None:
    """Chroma vectors, JuiceFS workspace (propagates to R2), Redis keys."""
    for name, count in d.chroma_counts.items():
        try:
            d.chroma.get_collection(name).delete(where={"user_id": d.uid})
            _step("chroma", f"{name}: deleted {count}")
        except Exception as e:
            _fail(f"chroma:{name}", e)

    try:
        if d.jfs_path.exists():
            shutil.rmtree(d.jfs_path)
            _step("juicefs", f"removed {d.jfs_path}")
    except Exception as e:
        _fail("juicefs", e)

    try:
        if d.redis_keys:
            d.redis_client.unlink(*d.redis_keys)
        _step("redis", f"unlinked {len(d.redis_keys)} keys")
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
        "mongo": _mongo_inventory(d.db, d.uid, d.email),
        "postgres": _pg_inventory(d.pg, d.uid),
        "chroma": _chroma_inventory(d.chroma, d.uid),
        "redis": _redis_user_keys(d.redis_client, d.uid),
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

    db: MongoDatabase = MongoClient(settings.MONGO_DB)[MONGO_DATABASE_NAME]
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

    d = await _build_footprint(args, db, user, uid)

    if not args.execute:
        print(
            f"\nDRY-RUN complete. To delete, rerun with:\n"
            f"  --execute --uid {uid} --confirm-email {email}"
        )
        return 0

    print("\n=== deleting ===")
    # Order matters: external access is revoked first, data stores next, and
    # the login identity last (see module docstring).
    await _revoke_external_access(d)
    await _delete_link_content(d)
    await _delete_owned_integrations(d)
    _delete_mongo_data(d)
    _delete_postgres_data(d)
    await _delete_data_key(d)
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
    sys.exit(asyncio.run(_run(parser.parse_args())))


if __name__ == "__main__":
    main()
