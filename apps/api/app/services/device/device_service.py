"""Device lifecycle: pairing, refresh-token rotation, server registration, listing.

Pairing follows RFC 8628 (device authorization grant): the daemon starts a
request and polls; the user approves it in a signed-in browser by its short
user_code. On approval a :class:Device row is created and a long-lived
refresh credential is issued. The daemon exchanges that credential (rotating it
each time) for short-lived connect JWTs.
"""

from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import secrets
from typing import TypedDict, cast
from urllib.parse import quote
import uuid

from sqlalchemy import delete, func, insert, select

from app.constants.cache import DEVICE_MANIFEST_CACHE_PREFIX, ONE_DAY_TTL
from app.constants.device_bridge import (
    DEVICE_CATEGORY,
    DEVICE_CODE_BYTES,
    DEVICE_PAIRING_PREFIX,
    DEVICE_REFRESH_RETRY_PREFIX,
    DEVICE_TRANSPORT,
    DEVICE_USER_CODE_PREFIX,
    DEVICE_WARMUP_COALESCE_PREFIX,
    DEVICE_WARMUP_COALESCE_SECONDS,
    FRAME_SERVER_REMOVE,
    MAX_ACTIVE_DEVICES_PER_USER,
    PAIRING_POLL_INTERVAL_SECONDS,
    PAIRING_TTL_SECONDS,
    USER_CODE_ALPHABET,
    USER_CODE_LENGTH,
    DeviceServerKind,
)
from app.constants.log_tags import LogTag
from app.db.postgresql import get_db_session
from app.db.redis import get_and_delete_cache, get_cache, redis_cache, set_cache
from app.db.repositories.bridge_devices import bridge_device_repository
from app.db.repositories.cache import CachePolicy, bump_generation, read_generation
from app.db.repositories.integrations import integration_repository
from app.db.tables.devices import Device, DeviceMCPServer
from app.db.unit_of_work import current_unit, unit_of_work
from app.helpers.integration_helpers import dedup_server_url_key
from app.helpers.mcp_helpers import get_frontend_url
from app.models.device_models import DeviceDocument, DeviceServerStatus, DeviceStatus
from app.models.integration_models import Integration
from app.models.mcp_config import MCPConfig
from app.schemas.device.manifest import DeviceManifestEntry
from app.schemas.device.responses import (
    PendingDeviceResponse,
    PollPairingResponse,
    StartPairingResponse,
)
from app.services.device.bridge import request_revoke, send_down
from app.services.integrations.user_integrations import (
    add_user_integration,
    invalidate_user_integration_caches,
)
from app.services.refresh_credential import (
    CredentialRevoked,
    InvalidRefreshToken,
    generate_refresh_token,
    hash_refresh_token,
    rotate_refresh_credential,
)
from app.utils.errors import create_error
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.wide_events import log

PAIRING_VERIFICATION_PATH = "/settings/devices/approve"
_UNKNOWN_CODE = "Pairing code is invalid or expired"


class PairingError(Exception):
    """Raised when a pairing action can't proceed (unknown/expired/denied code)."""


class PairingRecord(TypedDict, total=False):
    """The pairing start_pairing stores under the device code; approval fills the device fields."""

    status: str
    name: str
    platform: str | None
    daemon_version: str | None
    user_code: str
    requested_at: str
    device_id: str | None
    refresh_token: str | None


class PendingPairing(PairingRecord):
    """A pending pairing resolved from its user code, carrying the device code it is keyed by."""

    device_code: str


class _UserCodeMapping(TypedDict, total=False):
    device_code: str


def _pairing_key(device_code: str) -> str:
    return f"{DEVICE_PAIRING_PREFIX}{device_code}"


def _user_code_key(user_code: str) -> str:
    return f"{DEVICE_USER_CODE_PREFIX}{user_code}"


def _generate_user_code() -> str:
    raw = "".join(secrets.choice(USER_CODE_ALPHABET) for _ in range(USER_CODE_LENGTH))
    return f"{raw[:4]}-{raw[4:]}"


async def start_pairing(
    name: str, platform: str | None, daemon_version: str | None
) -> StartPairingResponse:
    """Create a pending pairing and return the codes for the daemon."""
    device_code = secrets.token_urlsafe(DEVICE_CODE_BYTES)
    user_code = _generate_user_code()

    record: PairingRecord = {
        "status": "pending",
        "name": name,
        "platform": platform,
        "daemon_version": daemon_version,
        "user_code": user_code,
        "requested_at": datetime.now(UTC).isoformat(),
        "device_id": None,
        # "refresh_token" is a schema placeholder overwritten on approval, not a
        # hardcoded credential (bandit B105 false positive).
        "refresh_token": None,  # nosec B105
    }
    stored = await set_cache(_pairing_key(device_code), record, ttl=PAIRING_TTL_SECONDS)
    code_mapping: _UserCodeMapping = {"device_code": device_code}
    code_stored = await set_cache(_user_code_key(user_code), code_mapping, ttl=PAIRING_TTL_SECONDS)
    if not (stored and code_stored):
        raise PairingError("Could not start pairing (Redis unavailable)")

    # Do not log the user_code — it is the credential that authorizes approving
    # this pending pairing.
    log.set(device={"operation": "start_pairing"})
    base = get_frontend_url().rstrip("/")
    return StartPairingResponse(
        device_code=device_code,
        user_code=user_code,
        # Prefilled so an approver only checks the device shown and clicks Approve,
        # signed in (the code alone grants nothing).
        verification_url=f"{base}{PAIRING_VERIFICATION_PATH}?code={quote(user_code)}",
        expires_in=PAIRING_TTL_SECONDS,
        interval=PAIRING_POLL_INTERVAL_SECONDS,
    )


def build_device_approve_url(user_code: str) -> str:
    """Build the signed-in approval page URL with the pairing code prefilled.

    The user, not the agent, must be signed in to confirm linking the device.
    """
    base = get_frontend_url().rstrip("/")
    return f"{base}{PAIRING_VERIFICATION_PATH}?code={quote(user_code.strip().upper())}"


async def lookup_pending_by_user_code(user_code: str) -> PendingPairing | None:
    """Resolve a browser-typed user_code to its pending pairing record."""
    raw_mapping = await get_cache(_user_code_key(user_code.strip().upper()))
    if not isinstance(raw_mapping, dict):
        return None
    mapping: _UserCodeMapping = cast(_UserCodeMapping, raw_mapping)
    device_code = mapping.get("device_code")
    if not device_code:
        return None
    raw_record = await get_cache(_pairing_key(device_code))
    if not isinstance(raw_record, dict):
        return None
    record: PairingRecord = cast(PairingRecord, raw_record)
    if record.get("status") != "pending":
        return None
    return {"device_code": device_code, **record}


async def describe_pending_pairing(user_code: str) -> PendingDeviceResponse:
    """Return what the device behind a pending code said about itself; the code stays usable."""
    pending: PendingPairing | None = await lookup_pending_by_user_code(user_code)
    # A pairing started before the request time was kept cannot say when it asked.
    if not pending or "requested_at" not in pending:
        raise PairingError(_UNKNOWN_CODE)
    return PendingDeviceResponse(
        name=pending["name"],
        platform=pending["platform"],
        requested_at=datetime.fromisoformat(pending["requested_at"]),
    )


async def _create_device(
    user_id: str,
    name: str,
    platform: str | None,
    daemon_version: str | None,
    client: str | None,
) -> tuple[str, str]:
    """Create an ACTIVE device for user_id and mint its refresh credential.

    The one place a device row is inserted, shared by the browser-approval and
    desktop self-pair flows, so the per-user active-device cap is enforced once
    for both. Returns (device_id, refresh_token); the caller captures these
    before the session closes rather than reading them off the expired row.
    """
    device_id = str(uuid.uuid4())
    refresh_token = generate_refresh_token()
    device = Device(
        id=device_id,
        user_id=user_id,
        name=name,
        platform=platform,
        daemon_version=daemon_version,
        client=client,
        status=DeviceStatus.ACTIVE,
        refresh_token_hash=hash_refresh_token(refresh_token),
    )
    async with get_db_session() as session:
        active_count = (
            await session.execute(
                select(func.count())
                .select_from(Device)
                .where(Device.user_id == user_id, Device.status == DeviceStatus.ACTIVE)
            )
        ).scalar_one()
        if active_count >= MAX_ACTIVE_DEVICES_PER_USER:
            raise create_error(
                message="Device limit reached",
                why=f"You already have {MAX_ACTIVE_DEVICES_PER_USER} active devices.",
                fix="Revoke a device you no longer use, then pair this one again.",
                status_code=409,
            )
        session.add(device)
        await session.commit()
    await _invalidate_device_manifest(user_id)
    return device_id, refresh_token


async def approve_pairing(user_id: str, user_code: str) -> tuple[str, str]:
    """Approve a pending pairing for user_id; create the device + refresh token.

    Returns (device_id, name) rather than the Device row itself, since the row
    comes back detached after the session below closes (session.commit()
    expires every mapped attribute, so accessing it raises DetachedInstanceError).
    """
    normalized = user_code.strip().upper()
    pending: PendingPairing | None = await lookup_pending_by_user_code(normalized)
    if not pending:
        raise PairingError(_UNKNOWN_CODE)

    # Taking the code is what admits this approval: of two racing on it, one gets it.
    code_key = _user_code_key(normalized)
    taken = await get_and_delete_cache(code_key)
    if taken is None:
        raise PairingError(_UNKNOWN_CODE)

    device_code = pending["device_code"]
    name = pending.get("name") or "Device"
    try:
        # CLI-paired devices keep client NULL for now (client-aware tooling is a
        # later task); only the desktop self-pair path stamps a client.
        device_id, refresh_token = await _create_device(
            user_id, name, pending.get("platform"), pending.get("daemon_version"), client=None
        )
    except Exception as error:
        # No device came of it (the cap, say), so the code still works on a second try.
        if not await set_cache(code_key, taken, ttl=PAIRING_TTL_SECONDS):
            raise PairingError("Pairing could not finish. Start pairing again.") from error
        raise

    record: dict[str, object] = {**pending}
    record.pop("device_code", None)
    record["status"] = "approved"
    record["device_id"] = device_id
    record["refresh_token"] = refresh_token
    await set_cache(_pairing_key(device_code), record, ttl=PAIRING_TTL_SECONDS)

    log.set(device={"operation": "approve_pairing", "device_id": device_id}, user={"id": user_id})
    return device_id, name


async def self_pair_device(
    user_id: str,
    name: str,
    platform: str,
    client: str,
    daemon_version: str | None,
) -> tuple[str, str]:
    """Pair a device for an already-authenticated user in one call.

    A UX collapse of the browser start→approve→poll flow for a host that already
    holds the user's session (the desktop app): no user_code round-trip. The
    refresh token is returned inline, since the same caller both pairs and stores
    it. Returns (device_id, refresh_token).
    """
    device_id, refresh_token = await _create_device(
        user_id, name, platform, daemon_version, client=client
    )
    log.set(device={"operation": "self_pair", "device_id": device_id}, user={"id": user_id})
    return device_id, refresh_token


async def poll_pairing(device_code: str) -> PollPairingResponse:
    """Daemon poll. On approved the pairing is consumed and won't poll again."""
    key = _pairing_key(device_code)
    seen = await get_cache(key)
    if not isinstance(seen, dict):
        return PollPairingResponse(status="expired")
    record: PairingRecord = cast(PairingRecord, seen)
    status = record.get("status")
    if status != "approved":
        return PollPairingResponse(status="pending")

    # Of two polls racing on an approved pairing, only the one that takes it gets the token.
    if await get_and_delete_cache(key) is None:
        return PollPairingResponse(status="expired")
    return PollPairingResponse(
        status="approved",
        device_id=record.get("device_id"),
        refresh_token=record.get("refresh_token"),
    )


async def _revoke_replayed_device(device: DeviceDocument) -> None:
    """Revoke a device whose already-rotated refresh token was replayed."""
    await _revoke_and_tear_down(device.user_id, device.id)
    log.warning(
        f"{LogTag.API} Device refresh-token reuse detected — revoking device",
        device_id=device.id,
    )
    # Audited here, not in the route: the caller only sees a generic PairingError, so a
    # handler-level record could not tell reuse from an unknown token.
    log.audit(
        "device revoked",
        actor=device.user_id,
        resource=device.id,
        reason="refresh_token_reuse",
    )


async def rotate_refresh_token(refresh_token: str) -> tuple[str, str, str]:
    """Validate + rotate a refresh credential. Returns (device_id, user_id, new_refresh_token)."""
    try:
        rotated = await rotate_refresh_credential(
            bridge_device_repository,
            refresh_token,
            retry_prefix=DEVICE_REFRESH_RETRY_PREFIX,
            on_replay=_revoke_replayed_device,
        )
    except InvalidRefreshToken as e:
        raise PairingError("Refresh token is invalid") from e
    except CredentialRevoked as e:
        raise PairingError("Device has been revoked") from e
    return rotated.credential_id, rotated.user_id, rotated.refresh_token


async def get_active_device(device_id: str) -> Device | None:
    """Return the device, or None when it is unknown or revoked."""
    async with get_db_session() as session:
        device = (
            await session.execute(select(Device).where(Device.id == device_id))
        ).scalar_one_or_none()
        if device is None or device.status != DeviceStatus.ACTIVE:
            return None
        return device


async def active_device_ids(device_ids: list[str]) -> set[str]:
    """Return which of device_ids are still paired; an unknown or revoked one is left out."""
    if not device_ids:
        return set()
    async with get_db_session() as session:
        rows = await session.execute(
            select(Device.id).where(Device.id.in_(device_ids), Device.status == DeviceStatus.ACTIVE)
        )
        return set(rows.scalars())


async def register_device_server(
    user_id: str,
    device_id: str,
    server_key: str,
    display_name: str,
    kind: DeviceServerKind = "stdio",
) -> DeviceMCPServer:
    """Register (idempotently) one MCP server a device exposes.

    Creates a device-managed integration the first time so the agent can reach
    the server's tools; re-registration (daemon restart) reuses the existing one.
    """
    async with get_db_session() as session:
        existing = (
            await session.execute(
                select(DeviceMCPServer).where(
                    DeviceMCPServer.device_id == device_id,
                    DeviceMCPServer.server_key == server_key,
                )
            )
        ).scalar_one_or_none()

        if existing is not None:
            existing.display_name = display_name
            existing.kind = kind
            existing.status = DeviceServerStatus.CONNECTED
            existing.error_message = None
            await session.commit()
            await _invalidate_device_manifest(user_id)
            await session.refresh(existing)
            return existing

    integration_id = str(uuid.uuid4())
    integration = await _server_integration(
        user_id, device_id, server_key, display_name, integration_id
    )

    # The integration row first: the server row references it, and both land or neither does.
    @unit_of_work
    async def create() -> DeviceMCPServer:
        await integration_repository.create(integration)
        await add_user_integration(user_id, integration_id)
        inserted = await current_unit().execute(
            insert(DeviceMCPServer)
            .values(
                device_id=device_id,
                user_id=user_id,
                integration_id=integration_id,
                server_key=server_key,
                display_name=display_name,
                kind=kind,
            )
            .returning(*DeviceMCPServer.__table__.columns)
        )
        return DeviceMCPServer(**inserted.one()._mapping)

    server = await create()
    await invalidate_user_integration_caches(user_id)
    await _invalidate_device_manifest(user_id)
    return server


def _device_server_url(device_id: str, server_key: str) -> str:
    """Synthetic URL that carries routing info through the existing mcp_config shape."""
    return f"device://{device_id}/{server_key}"


async def _device_display_name(device_id: str) -> str:
    """Return the paired device's name, or a fallback if the row is gone (self-heal races)."""
    async with get_db_session() as session:
        name = (
            await session.execute(select(Device.name).where(Device.id == device_id))
        ).scalar_one_or_none()
    return name or "this device"


async def _server_integration(
    user_id: str, device_id: str, server_key: str, display_name: str, integration_id: str
) -> Integration:
    device_name = await _device_display_name(device_id)
    # Synthetic device:// URL, so the dedup key is total — but compute it through
    # the same canonical helper as every other custom integration.
    device_url = _device_server_url(device_id, server_key)
    return Integration(
        integration_id=integration_id,
        name=display_name,
        # The subagent's discovery description inherits this: it's how the agent
        # learns the server is on the user's machine, reached via these tools
        # (not run_on_device). Names the device to match the manifest.
        description=(
            f'MCP server hosted on your device "{device_name}". Its tools run '
            f"locally on that machine, not the cloud sandbox."
        ),
        category=DEVICE_CATEGORY,
        managed_by="mcp",
        source="custom",
        is_public=False,
        created_by=user_id,
        icon_url=None,
        display_priority=0,
        is_featured=False,
        mcp_config=MCPConfig(
            server_url=device_url,
            server_url_normalized=dedup_server_url_key(device_url),
            requires_auth=False,
            auth_type="none",
            transport=DEVICE_TRANSPORT,
        ),
        created_at=datetime.now(UTC),
        published_at=None,
    )


async def _remove_server_cloud_mirror(user_id: str, integration_id: str) -> None:
    """Drop a device server's cloud-side mirror: the integration row (its user link cascades) and caches.

    The Postgres row is deleted by callers, not here.
    """
    await integration_repository.delete(integration_id)
    await invalidate_user_integration_caches(user_id)


async def _send_server_remove(device_id: str, server_key: str) -> None:
    """Tell the daemon to drop a server from its local config (best-effort).

    Delivered only if the device is online; on a miss the HELLO reconcile on the
    next connect is the backstop, unless the daemon still has it configured.
    """
    try:
        await send_down(device_id, {"t": FRAME_SERVER_REMOVE, "key": server_key})
    except Exception as e:
        log.warning(
            f"{LogTag.API} Failed to send server-remove to device",
            device_id=device_id,
            server_key=server_key,
            error=str(e),
            error_type=type(e).__name__,
        )


async def deregister_device_server(
    user_id: str, device_id: str, server_key: str, *, notify_device: bool
) -> bool:
    """Fully remove one device MCP server: Postgres row plus cloud mirror.

    Returns False if the server was already gone.
    """
    async with get_db_session() as session:
        server = (
            await session.execute(
                select(DeviceMCPServer).where(
                    DeviceMCPServer.device_id == device_id,
                    DeviceMCPServer.server_key == server_key,
                )
            )
        ).scalar_one_or_none()
        if server is None:
            return False
        integration_id = server.integration_id
        await session.delete(server)
        await session.commit()

    await _invalidate_device_manifest(user_id)
    await _remove_server_cloud_mirror(user_id, integration_id)
    if notify_device:
        await _send_server_remove(device_id, server_key)
    return True


async def device_server_for_integration(integration_id: str) -> DeviceMCPServer | None:
    """Return the device server row behind an integration; None when it is not a device server."""
    async with get_db_session() as session:
        return (
            await session.execute(
                select(DeviceMCPServer).where(DeviceMCPServer.integration_id == integration_id)
            )
        ).scalar_one_or_none()


async def forget_deleted_device_server(server: DeviceMCPServer) -> None:
    """Refresh the owner's manifest and tell the daemon to drop a server whose row went with its integration."""
    await _invalidate_device_manifest(server.user_id)
    await _send_server_remove(server.device_id, server.server_key)


async def reconcile_device_servers(user_id: str, device_id: str, reported_keys: list[str]) -> None:
    """Prune server rows the daemon no longer exposes.

    The device's local config is the source of truth. Driven by the HELLO
    frame the daemon sends on connect.
    """
    reported = set(reported_keys)
    servers = (await list_device_servers([device_id])).get(device_id, [])
    stale = [s for s in servers if s.server_key not in reported]
    for server in stale:
        await deregister_device_server(user_id, device_id, server.server_key, notify_device=False)
    if stale:
        log.set(
            device={"operation": "reconcile_servers", "device_id": device_id},
            pruned=len(stale),
        )


#: Generation scoped so a write orphans the previous manifest key: a read that
#: computed before the write and stores after it lands under the old generation
#: and is never served. The TTL only bounds orphaned keys.
_DEVICE_MANIFEST_POLICY = CachePolicy(prefix=DEVICE_MANIFEST_CACHE_PREFIX, query_ttl=ONE_DAY_TTL)


async def get_device_manifest(user_id: str) -> list[DeviceManifestEntry]:
    """Return the user's active devices and the servers they expose, cached per user.

    Keys are generation scoped: _invalidate_device_manifest bumps the user's
    generation on every structural device/server write, orphaning the old entry.
    build_connected_devices_manifest reads this once per turn instead of paying
    two Postgres queries.
    """
    policy = _DEVICE_MANIFEST_POLICY
    generation = await read_generation(policy, user_id)
    key: str | None = None
    if generation is not None:
        key = policy.query_key(user_id, generation, "manifest", "v1")
        cached = await get_cache(key, model=list[DeviceManifestEntry])
        if cached is not None:
            return cached
    manifest = await _compute_device_manifest(user_id)
    if key is not None:
        await set_cache(key, manifest, ttl=policy.query_ttl, model=list[DeviceManifestEntry])
    return manifest


async def _compute_device_manifest(user_id: str) -> list[DeviceManifestEntry]:
    devices = await list_devices(user_id)
    if not devices:
        return []
    servers_by_device = await list_device_servers([device.id for device in devices])
    return [
        DeviceManifestEntry(
            id=device.id,
            name=device.name,
            platform=device.platform,
            servers=[server.display_name for server in servers_by_device.get(device.id, [])],
        )
        for device in devices
    ]


async def _invalidate_device_manifest(user_id: str) -> None:
    """Orphan the user's cached device manifest after a structural write."""
    await bump_generation(_DEVICE_MANIFEST_POLICY, user_id)


async def list_devices(user_id: str) -> list[Device]:
    """Return the user's active devices, newest first; revoked ones are left out."""
    async with get_db_session() as session:
        result = await session.execute(
            select(Device)
            .where(Device.user_id == user_id, Device.status == DeviceStatus.ACTIVE)
            .order_by(Device.created_at.desc())
        )
        return list(result.scalars().all())


async def list_device_servers(device_ids: list[str]) -> dict[str, list[DeviceMCPServer]]:
    """Group MCP servers by device id; a device with none has no entry."""
    if not device_ids:
        return {}
    async with get_db_session() as session:
        result = await session.execute(
            select(DeviceMCPServer).where(DeviceMCPServer.device_id.in_(device_ids))
        )
        grouped: dict[str, list[DeviceMCPServer]] = {}
        for server in result.scalars().all():
            grouped.setdefault(server.device_id, []).append(server)
        return grouped


async def record_device_server_sync(integration_id: str, *, error: str | None = None) -> None:
    """Stamp a device server's warm-connect outcome (connected+synced, or an error)."""
    async with get_db_session() as session:
        server = (
            await session.execute(
                select(DeviceMCPServer).where(DeviceMCPServer.integration_id == integration_id)
            )
        ).scalar_one_or_none()
        if server is None:
            # Revoked mid-warmup — nothing to record.
            return
        if error is None:
            server.status = DeviceServerStatus.CONNECTED
            server.error_message = None
            server.tools_synced_at = datetime.now(UTC)
        else:
            server.status = DeviceServerStatus.ERROR
            server.error_message = error[:2000]
        await session.commit()


async def enqueue_device_server_warmup(
    device_id: str, server_keys: list[str] | None = None
) -> None:
    """Queue a background warm-connect so a device's MCP tools become discoverable.

    Bursts collapse into one job via a deterministic ARQ job id; repeats past
    the job's life are skipped by a short-TTL SETNX marker instead. Best-effort:
    a Redis outage raises, and the caller falls back to the next connect
    re-driving the warmup.
    """
    scope = ",".join(sorted(server_keys)) if server_keys is not None else "all"
    work_key = hashlib.sha256(scope.encode()).hexdigest()
    marker = f"{DEVICE_WARMUP_COALESCE_PREFIX}{device_id}:{work_key}"
    claimed = await redis_cache.client.set(marker, "1", nx=True, ex=DEVICE_WARMUP_COALESCE_SECONDS)
    if not claimed:
        return
    pool = await RedisPoolManager.get_pool()
    await enqueue_worker_job(
        pool,
        "warm_device_servers",
        device_id,
        server_keys,
        _job_id=f"device-warmup:{device_id}:{work_key}",
    )


async def _device_server_integration_ids(device_id: str) -> list[str]:
    """Integration ids of every MCP server a device exposes, read in the open unit of work."""
    rows = await current_unit().execute(
        select(DeviceMCPServer.integration_id).where(DeviceMCPServer.device_id == device_id)
    )
    return [str(integration_id) for integration_id in rows.scalars()]


@unit_of_work
async def _revoke_with_integrations(user_id: str, device_id: str) -> bool:
    """Mark the device revoked and drop its server integrations together; False when the user holds no such device."""
    if await bridge_device_repository.revoke(device_id, user_id=user_id) is None:
        return False
    for integration_id in await _device_server_integration_ids(device_id):
        await integration_repository.delete(integration_id)
    return True


async def _teardown_revoked_device(user_id: str, device_id: str) -> None:
    """Drop a revoked device's server rows and the user's integration caches, and close its live socket."""
    await invalidate_user_integration_caches(user_id)
    # Drop the device's server rows too, so a revoked device leaves nothing
    # dangling behind (the FK cascade only fires on a hard device delete).
    async with get_db_session() as session:
        await session.execute(delete(DeviceMCPServer).where(DeviceMCPServer.device_id == device_id))
        await session.commit()
    await request_revoke(device_id)


async def _revoke_and_tear_down(user_id: str, device_id: str) -> bool:
    """Revoke the device, then drop its server rows and live socket; False when the user holds no such device."""
    if not await _revoke_with_integrations(user_id, device_id):
        return False
    await _invalidate_device_manifest(user_id)
    await _teardown_revoked_device(user_id, device_id)
    return True


async def revoke_device(user_id: str, device_id: str) -> bool:
    """Revoke a device: mark revoked, tear down its server integrations, drop its socket."""
    if not await _revoke_and_tear_down(user_id, device_id):
        return False
    log.set(device={"operation": "revoke", "device_id": device_id}, user={"id": user_id})
    return True
