"""Device bridge REST: pairing, token exchange, server registration, management.

Auth contexts differ per route:
  * ``/device/pair/start|poll`` and ``/device/token`` — no user session (the
    daemon isn't logged in); they self-authenticate via the pairing/refresh
    credential. Excluded from WorkOS middleware.
  * ``/device/servers`` — authenticated by the device connect JWT (the daemon).
  * everything else — a signed-in user session.
"""

import re
from typing import Final

from fastapi import APIRouter, Depends, Header, HTTPException

from app.api.v1.dependencies.oauth_dependencies import get_user_id
from app.constants.auth import AUDIT_ACTOR_DEVICE_DAEMON
from app.constants.device_bridge import ANDROID_PLATFORM, DEVICE_CAPABILITY_PATTERN
from app.constants.log_tags import LogTag
from app.schemas.device.requests import (
    ApprovePairingRequest,
    DeviceGrantRequest,
    DeviceTokenRequest,
    PollPairingRequest,
    RegisterServerRequest,
    RegisterWakeTokenRequest,
    SelfPairRequest,
    StartPairingRequest,
)
from app.schemas.device.responses import (
    CapabilityCatalogResponse,
    DeregisterServerResponse,
    DeviceGrantMutationResponse,
    DeviceListResponse,
    DevicePairApproveResponse,
    DeviceResponse,
    DeviceRevokeResponse,
    DeviceServerResponse,
    DeviceTokenClaims,
    DeviceTokenResponse,
    PollPairingResponse,
    RegisterServerResponse,
    SelfPairResponse,
    StartPairingResponse,
    WakeTokenResponse,
)
from app.services.analytics_service import capture
from app.services.device.bridge import online_device_ids
from app.services.device.device_auth import create_device_token, verify_device_token
from app.services.device.device_service import (
    PairingError,
    approve_pairing,
    build_capability_catalog,
    deregister_device_server,
    enqueue_device_server_warmup,
    get_active_device,
    list_device_servers,
    list_devices,
    poll_pairing,
    register_device_server,
    revoke_device,
    rotate_refresh_token,
    self_pair_device,
    start_pairing,
)
from app.services.device.grants import (
    grant_capability,
    list_grants_for_devices,
    revoke_capability,
)
from app.services.device.wake import register_wake_token, remove_wake_token
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.devices import DeviceApproved, DeviceRevoked, DeviceSelfPaired
from shared.py.device.capabilities import is_known_capability
from shared.py.wide_events import log

router = APIRouter(prefix="/device", tags=["Device Bridge"])

NON_ANDROID_CAPABILITY_PATTERN: Final[re.Pattern[str]] = re.compile(DEVICE_CAPABILITY_PATTERN)


async def _current_device(authorization: str = Header(default="")) -> DeviceTokenClaims:
    """Resolve the device from its connect JWT, or 401.

    Re-checks the device is still active (mirrors the WS handler): a revoked
    device must not act on a still-valid connect JWT, or it could re-register the
    server integrations the revoke just deleted, up to the token TTL.
    """
    token = authorization[7:] if authorization.startswith("Bearer ") else None
    info: DeviceTokenClaims | None = verify_device_token(token) if token else None
    if not info:
        raise HTTPException(status_code=401, detail="Invalid or missing device token")
    device = await get_active_device(info["device_id"])
    if device is None or device.user_id != info["user_id"]:
        raise HTTPException(status_code=401, detail="Device is not active")
    return info


@router.post("/pair/start")
async def pair_start(payload: StartPairingRequest) -> StartPairingResponse:
    """Start a device pairing request (RFC 8628); returns the codes for the daemon."""
    log.set(device={"operation": "pair_start", "name": payload.name})
    try:
        result = await start_pairing(payload.name, payload.platform, payload.daemon_version)
    except PairingError as e:
        log.audit(
            "device pairing start failed",
            actor=AUDIT_ACTOR_DEVICE_DAEMON,
            resource=payload.name,
            error_type=type(e).__name__,
        )
        raise HTTPException(status_code=503, detail=str(e)) from e
    # The device_code and user_code in `result` are the pairing credentials — the
    # record names the device that requested them, never the codes themselves.
    log.audit(
        "device pairing started",
        actor=AUDIT_ACTOR_DEVICE_DAEMON,
        resource=payload.name,
        platform=payload.platform,
    )
    return result


@router.post("/pair/poll")
async def pair_poll(payload: PollPairingRequest) -> PollPairingResponse:
    """Daemon polls for the user's browser approval of a pending pairing."""
    log.set(device={"operation": "pair_poll"})
    result = await poll_pairing(payload.device_code)
    log.set_ns("device", pairing_status=result.status)
    # Audited on the terminal transition only: `approved` hands over the
    # refresh credential exactly once, vs up to ~180 heartbeat polls per
    # pairing that would bury it — polling stays queryable via the wide event.
    if result.status == "approved":
        log.audit(
            "device credential issued",
            actor=AUDIT_ACTOR_DEVICE_DAEMON,
            resource=result.device_id,
            flow="pairing_poll",
        )
    return result


@router.post("/pair/approve", status_code=200)
async def pair_approve(
    payload: ApprovePairingRequest, user_id: str = Depends(get_user_id)
) -> DevicePairApproveResponse:
    """Approve a pending pairing from the signed-in browser by its short user code."""
    log.set(device={"operation": "pair_approve"}, user={"id": user_id})
    try:
        device_id, name = await approve_pairing(user_id, payload.user_code)
    except PairingError as e:
        # The user_code is the credential that authorizes this approval — the
        # record carries the approver and the reason, never the code.
        log.audit(
            "device pairing approval failed",
            actor=user_id,
            error_type=type(e).__name__,
            reason=str(e),
        )
        raise HTTPException(status_code=400, detail=str(e)) from e
    log.audit("device pairing approved", actor=user_id, resource=device_id)
    capture(UserId(user_id), DeviceApproved())
    return DevicePairApproveResponse(device_id=device_id, name=name)


@router.post("/self-pair", status_code=200)
async def self_pair(
    payload: SelfPairRequest, user_id: str = Depends(get_user_id)
) -> SelfPairResponse:
    """Pair the authenticated host as its own device in one call (no user_code).

    A UX collapse of start→approve→poll for a host that already holds the user's
    session (the desktop app). The JSON body is the CSRF control — it forces a
    CORS preflight the allowlist rejects.
    """
    log.set(device={"operation": "self_pair", "client": payload.client}, user={"id": user_id})
    device_id, refresh_token = await self_pair_device(
        user_id, payload.name, payload.platform, payload.client, payload.daemon_version
    )
    log.set_ns("device", device_id=device_id)
    log.audit("device credential issued", actor=user_id, resource=device_id, flow="self_pair")
    capture(UserId(user_id), DeviceSelfPaired(client=payload.client, platform=payload.platform))
    return SelfPairResponse(device_id=device_id, refresh_token=refresh_token, name=payload.name)


@router.post("/token")
async def device_token(payload: DeviceTokenRequest) -> DeviceTokenResponse:
    """Exchange (and rotate) the refresh credential for a short-lived connect JWT."""
    # Set before the exchange so a rejected credential — the event worth seeing —
    # still carries the device context instead of emitting bare.
    log.set(device={"operation": "token_exchange"})
    try:
        device_id, user_id, new_refresh = await rotate_refresh_token(payload.refresh_token)
    except PairingError as e:
        # No principal to name: the presented refresh token resolved to no active
        # device (unknown, replayed, or revoked). Never log the token itself.
        log.audit(
            "device token exchange rejected",
            actor=AUDIT_ACTOR_DEVICE_DAEMON,
            error_type=type(e).__name__,
            reason=str(e),
        )
        raise HTTPException(status_code=401, detail=str(e)) from e
    access_token, expires_in = create_device_token(device_id, user_id)
    log.set_ns("device", device_id=device_id)
    log.audit("device token exchanged", actor=user_id, resource=device_id)
    return DeviceTokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        refresh_token=new_refresh,
    )


@router.post("/servers")
async def register_server(
    payload: RegisterServerRequest, device: DeviceTokenClaims = Depends(_current_device)
) -> RegisterServerResponse:
    """Register (or re-register) one MCP server the device exposes; authed by the device JWT."""
    log.set(
        device={"operation": "register_server", "id": device["device_id"]},
        user={"id": device["user_id"]},
    )
    server = await register_device_server(
        device["user_id"],
        device["device_id"],
        payload.server_key,
        payload.display_name,
        payload.kind,
    )
    # Warm-connect off the request path so the server's tools get indexed and
    # become discoverable. Best-effort: registration must still succeed if Redis
    # is down (the device-online transition re-drives it).
    try:
        await enqueue_device_server_warmup(device["device_id"], [server.server_key])
    except Exception as e:
        log.warning(
            f"{LogTag.API} Failed to enqueue device server warmup",
            device_id=device["device_id"],
            error=str(e),
            error_type=type(e).__name__,
        )
    return RegisterServerResponse(
        integration_id=server.integration_id, server_key=server.server_key
    )


@router.delete("/servers/{server_key}", status_code=200)
async def deregister_server(
    server_key: str, device: DeviceTokenClaims = Depends(_current_device)
) -> DeregisterServerResponse:
    """Remove one MCP server the device no longer exposes; authed by the device JWT.

    The daemon calls this right after dropping the server from its local config,
    so it does not need to be told to remove it again (notify_device=False)."""
    log.set(
        device={"operation": "deregister_server", "id": device["device_id"]},
        user={"id": device["user_id"]},
    )
    removed = await deregister_device_server(
        device["user_id"], device["device_id"], server_key, notify_device=False
    )
    return DeregisterServerResponse(server_key=server_key, removed=removed)


@router.get("/list")
async def list_user_devices(user_id: str = Depends(get_user_id)) -> DeviceListResponse:
    """List the current user's active devices with their online status and servers."""
    log.set(device={"operation": "list"}, user={"id": user_id})
    devices = await list_devices(user_id)
    device_ids = [d.id for d in devices]
    online = await online_device_ids(device_ids)
    servers_by_device = await list_device_servers(device_ids)
    grants_by_device = await list_grants_for_devices(device_ids)

    responses: list[DeviceResponse] = []
    for device in devices:
        servers = servers_by_device.get(device.id, [])
        responses.append(
            DeviceResponse(
                id=device.id,
                name=device.name,
                platform=device.platform,
                daemon_version=device.daemon_version,
                status=device.status.value,
                online=device.id in online,
                last_seen_at=device.last_seen_at,
                created_at=device.created_at,
                servers=[
                    DeviceServerResponse(
                        server_key=s.server_key,
                        display_name=s.display_name,
                        integration_id=s.integration_id,
                        kind=s.kind,
                        status=s.status.value,
                        tools_synced_at=s.tools_synced_at,
                    )
                    for s in servers
                ],
                capability_status=device.capability_status,
                grants=sorted(grants_by_device.get(device.id, set())),
            )
        )
    log.set_ns("device", result_count=len(responses))
    return DeviceListResponse(devices=responses)


@router.get("/capabilities")
async def list_capabilities(user_id: str = Depends(get_user_id)) -> CapabilityCatalogResponse:
    """Return the grantable capability catalog the Devices settings UI renders."""
    log.set(device={"operation": "capabilities"}, user={"id": user_id})
    catalog = build_capability_catalog()
    log.set_ns("device", catalog_version=catalog.version, capability_count=len(catalog.items))
    return catalog


async def _require_grantable(user_id: str, device_id: str, capability: str) -> None:
    """Return the user's active device when it can hold this capability, else raise 404 or 400."""
    device = await get_active_device(device_id)
    if device is None or device.user_id != user_id:
        raise HTTPException(status_code=404, detail="Device not found")
    if device.platform == ANDROID_PLATFORM:
        valid = is_known_capability(capability)
    else:
        valid = NON_ANDROID_CAPABILITY_PATTERN.fullmatch(capability) is not None
    if not valid:
        raise AppError(
            message="Unknown capability",
            why=f"{capability!r} is not a capability this device can hold",
            fix="Use a key from GET /device/capabilities, or a tool name the device registered",
            status_code=400,
            code="device_capability_unknown",
        )


@router.put("/{device_id}/grants", status_code=200)
async def grant_device_capability(
    device_id: str,
    payload: DeviceGrantRequest,
    user_id: str = Depends(get_user_id),
) -> DeviceGrantMutationResponse:
    """Grant one capability on a device (default deny; idempotent)."""
    log.set(
        device={
            "operation": "grant_capability",
            "device_id": device_id,
            "capability": payload.capability,
        },
        user={"id": user_id},
    )
    await _require_grantable(user_id, device_id, payload.capability)
    grants = await grant_capability(user_id, device_id, payload.capability)
    return DeviceGrantMutationResponse(
        device_id=device_id,
        capability=payload.capability,
        granted=True,
        grants=grants,
    )


@router.delete("/{device_id}/grants/{capability:path}", status_code=200)
async def revoke_device_capability(
    device_id: str,
    capability: str,
    user_id: str = Depends(get_user_id),
) -> DeviceGrantMutationResponse:
    """Revoke one capability from a device (idempotent)."""
    log.set(
        device={"operation": "revoke_capability", "device_id": device_id, "capability": capability},
        user={"id": user_id},
    )
    await _require_grantable(user_id, device_id, capability)
    grants = await revoke_capability(user_id, device_id, capability)
    return DeviceGrantMutationResponse(
        device_id=device_id,
        capability=capability,
        granted=False,
        grants=grants,
    )


@router.post("/wake-token", status_code=200)
async def register_wake_token_route(
    payload: RegisterWakeTokenRequest,
    device: DeviceTokenClaims = Depends(_current_device),
) -> WakeTokenResponse:
    """Register the Android app's FCM token for recovery wake; authed by the device JWT."""
    log.set(
        device={"operation": "register_wake_token", "id": device["device_id"]},
        user={"id": device["user_id"]},
    )
    await register_wake_token(device["user_id"], device["device_id"], payload.token)
    return WakeTokenResponse(registered=True)


@router.delete("/wake-token", status_code=200)
async def remove_wake_token_route(
    device: DeviceTokenClaims = Depends(_current_device),
) -> WakeTokenResponse:
    """Forget the Android app's wake token (user disabled wake or signs out)."""
    log.set(
        device={"operation": "remove_wake_token", "id": device["device_id"]},
        user={"id": device["user_id"]},
    )
    await remove_wake_token(device["device_id"])
    return WakeTokenResponse(registered=False)


@router.delete("/{device_id}", status_code=200)
async def revoke(device_id: str, user_id: str = Depends(get_user_id)) -> DeviceRevokeResponse:
    """Revoke a device and tear down its server integrations."""
    log.set(device={"operation": "revoke", "device_id": device_id}, user={"id": user_id})
    if not await revoke_device(user_id, device_id):
        raise HTTPException(status_code=404, detail="Device not found")
    capture(UserId(user_id), DeviceRevoked())
    return DeviceRevokeResponse(device_id=device_id, status="revoked")
