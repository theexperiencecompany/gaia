"""Start and end a linked phone's sign-in: its session and its push tokens end together, or neither does."""

from app.db.repositories.device_tokens import device_token_repository
from app.db.repositories.mobile_devices import mobile_devices_repository
from app.db.unit_of_work import unit_of_work
from app.models.mobile_device_models import (
    MobileDeviceDocument,
    MobileDeviceLink,
    PhoneIdentity,
)
from app.utils.mobile_device_tokens import hash_mobile_device_token, new_mobile_device_token


async def link_phone(user_id: str, phone: PhoneIdentity) -> str:
    """Record the phone as the user's and return its new token; only the token's hash is kept."""
    token = new_mobile_device_token()
    await mobile_devices_repository.record_link(
        MobileDeviceLink(
            user_id=user_id,
            device_id=phone.device_id,
            name=phone.device_name,
            model=phone.device_model,
            platform=phone.platform,
            os_version=phone.os_version,
            token_hash=hash_mobile_device_token(token),
        )
    )
    return token


async def unlink_phone(phone_id: str, user_id: str) -> bool:
    """Sign out a phone its owner unlinked elsewhere; False when it is not linked to them."""
    phone = await mobile_devices_repository.get(phone_id, user_id=user_id)
    return phone is not None and await _end_sign_in(phone)


async def sign_out_phone(token: str) -> bool:
    """Sign out the phone holding this bearer token; False when it was unlinked already."""
    phone = await mobile_devices_repository.get_by_token_hash(hash_mobile_device_token(token))
    return phone is not None and await _end_sign_in(phone)


@unit_of_work
async def _end_sign_in(phone: MobileDeviceDocument) -> bool:
    await device_token_repository.delete_for_device(phone.user_id, phone.device_id)
    return await mobile_devices_repository.delete(phone.id, user_id=phone.user_id)
