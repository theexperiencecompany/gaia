"""Recovery wake for an Android device whose tunnel is down.

The WebSocket is the primary channel and the only one that carries work. When
it is absent the server can still ask the OS to restart the bridge app through
FCM, then wait for the app's presence key to reappear. Desktop devices have no
wake path: their daemon is started by the user.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import delete, select

from app.constants.device_bridge import (
    ANDROID_PLATFORM,
    DEVICE_WAKE_POLL_SECONDS,
    DEVICE_WAKE_TIMEOUT_SECONDS,
    WAKE_PROVIDER_FCM,
)
from app.constants.log_tags import LogTag
from app.db.postgresql import get_db_session
from app.models.device import DeviceWakeToken
from app.services.device import fcm
from app.services.device.bridge import is_online
from shared.py.wide_events import log


async def register_wake_token(
    user_id: str, device_id: str, token: str, *, provider: str = WAKE_PROVIDER_FCM
) -> None:
    """Store the device's current push token, replacing its previous one.

    An FCM token belongs to one app install, so re-registering it moves it to
    this device only; a stale row under another device is deleted rather than
    left to receive a wake for a phone that no longer owns the token.
    """
    async with get_db_session() as session:
        await session.execute(
            delete(DeviceWakeToken).where(
                DeviceWakeToken.token == token, DeviceWakeToken.device_id != device_id
            )
        )
        existing = (
            await session.execute(
                select(DeviceWakeToken).where(
                    DeviceWakeToken.device_id == device_id,
                    DeviceWakeToken.provider == provider,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                DeviceWakeToken(
                    device_id=device_id,
                    user_id=user_id,
                    provider=provider,
                    token=token,
                )
            )
        else:
            existing.token = token
            existing.user_id = user_id
        await session.commit()
    log.set(device={"operation": "register_wake_token", "device_id": device_id})
    log.info(f"{LogTag.API} Device wake token registered", provider=provider)


async def remove_wake_token(device_id: str, *, provider: str = WAKE_PROVIDER_FCM) -> None:
    """Forget the device's push token (called when the app turns wake off)."""
    async with get_db_session() as session:
        await session.execute(
            delete(DeviceWakeToken).where(
                DeviceWakeToken.device_id == device_id,
                DeviceWakeToken.provider == provider,
            )
        )
        await session.commit()


async def _device_wake_token(device_id: str, provider: str) -> str | None:
    async with get_db_session() as session:
        token = (
            await session.execute(
                select(DeviceWakeToken.token).where(
                    DeviceWakeToken.device_id == device_id,
                    DeviceWakeToken.provider == provider,
                )
            )
        ).scalar_one_or_none()
    return token


async def send_wake(device_id: str) -> bool:
    """Ask the device's push provider to wake it; False when wake is unavailable.

    Unconfigured FCM or a missing/expired token is a normal deployment state for
    a phone that has never registered, not an error the caller can act on — so
    it returns False and the caller reports the device unreachable.
    """
    if not fcm.is_configured():
        return False
    token = await _device_wake_token(device_id, WAKE_PROVIDER_FCM)
    if token is None:
        return False
    try:
        await fcm.send_wake(token)
    except fcm.WakeNotConfigured as e:
        log.warning(f"{LogTag.API} Device wake unavailable", reason=str(e))
        return False
    except fcm.WakeDeliveryError as e:
        log.warning(f"{LogTag.API} Device wake failed", reason=str(e))
        return False
    log.set(device={"operation": "wake", "device_id": device_id})
    return True


async def wake_and_wait(
    device_id: str,
    *,
    platform: str | None,
    timeout: float = DEVICE_WAKE_TIMEOUT_SECONDS,
) -> bool:
    """Wake an offline device and wait for its tunnel; True when it becomes online.

    A device that is already online returns immediately without a push. Desktop
    devices, or an Android device with no token, wait for nothing.
    """
    if await is_online(device_id):
        return True
    if platform != ANDROID_PLATFORM:
        return False
    if not await send_wake(device_id):
        return False

    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(DEVICE_WAKE_POLL_SECONDS)
        if await is_online(device_id):
            return True
    log.warning(
        f"{LogTag.API} Device did not reconnect after wake", device_id=device_id, timeout=timeout
    )
    return False
