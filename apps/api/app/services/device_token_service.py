"""Turn notifications on and off for one phone of a user's."""

from app.constants.error_codes import TOO_MANY_PHONES
from app.constants.notifications import MAX_DEVICES_PER_USER
from app.db.repositories.device_tokens import device_token_repository
from app.models.device_token_models import PushTokenRequest
from app.services.analytics_service import capture
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.notifications import (
    NotificationPushDisabled,
    NotificationPushEnabled,
)


async def turn_on(user_id: str, phone: PushTokenRequest) -> None:
    """Send the user's notifications to this phone too; the app repeats it on every open, which keeps the phone in reach."""
    others = await device_token_repository.count_other_phones(user_id, phone.device_id)
    if others >= MAX_DEVICES_PER_USER:
        raise AppError(
            message=f"Notifications are already on for {MAX_DEVICES_PER_USER} phones",
            fix="Turn them off on a phone you no longer use, or unlink it on the web.",
            status_code=409,
            code=TOO_MANY_PHONES,
        )
    is_new = await device_token_repository.register(
        user_id=user_id, token=phone.token, platform=phone.platform, device_id=phone.device_id
    )
    if is_new:
        capture(UserId(user_id), NotificationPushEnabled(platform=phone.platform.value))


async def turn_off(user_id: str, device_id: str) -> None:
    """Send nothing more to this phone; the user's other phones keep theirs."""
    if await device_token_repository.delete_for_device(user_id, device_id):
        capture(UserId(user_id), NotificationPushDisabled())
