"""A phone that is signed out or unlinked holds no session and gets no more pushes, on real Postgres."""

from datetime import UTC, datetime

from fastapi import Request, Response
import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.api.v1.endpoints.mobile_auth import unlink_mobile_device
from app.api.v1.endpoints.user import logout
from app.db.repositories.device_tokens import device_token_repository
from app.db.repositories.mobile_devices import mobile_devices_repository
from app.models.device_token_models import PlatformType
from app.models.mobile_device_models import MobileDeviceDocument, MobileDeviceLink
from app.models.user_models import AuthenticatedUser
from app.services.mobile_device_service import sign_out_phone, unlink_phone
from app.utils.mobile_device_tokens import hash_mobile_device_token

LONG_AGO = datetime(2026, 1, 1, tzinfo=UTC)
USER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91cd"
THIS_PHONE = "install-1"
OTHER_PHONE = "install-2"
THEIR_PHONE = "install-3"

pytestmark = pytest.mark.usefixtures("pg_engine")


def _bearer(user_id: str, device_id: str) -> str:
    return f"gmd_{user_id}-{device_id}"


def _push_token(user_id: str, device_id: str) -> str:
    return f"ExponentPushToken[{user_id}-{device_id}]"


async def _link(user_id: str, device_id: str) -> MobileDeviceDocument:
    device, _ = await mobile_devices_repository.record_link(
        MobileDeviceLink(
            user_id=user_id,
            device_id=device_id,
            name="Test iPhone",
            token_hash=hash_mobile_device_token(_bearer(user_id, device_id)),
        )
    )
    await device_token_repository.register(
        user_id=user_id,
        token=_push_token(user_id, device_id),
        platform=PlatformType.IOS,
        device_id=device_id,
    )
    return device


@pytest.fixture
async def phone(make_user: MakeUser) -> MobileDeviceDocument:
    """Link this phone and another one to USER; OTHER was signed in on this one before, and has their own."""
    await make_user(USER)
    await make_user(OTHER)
    await _link(USER, OTHER_PHONE)
    await _link(OTHER, THIS_PHONE)
    await _link(OTHER, THEIR_PHONE)
    return await _link(USER, THIS_PHONE)


async def _signed_in(user_id: str, device_id: str) -> bool:
    token_hash = hash_mobile_device_token(_bearer(user_id, device_id))
    return await mobile_devices_repository.get_by_token_hash(token_hash) is not None


async def _assert_only_this_phone_is_gone() -> None:
    assert not await _signed_in(USER, THIS_PHONE)
    assert await _signed_in(USER, OTHER_PHONE)
    assert await _signed_in(OTHER, THIS_PHONE)
    # The row itself: an unlinked phone's token is out of reach even when it is left behind.
    this_token = _push_token(USER, THIS_PHONE)
    assert await device_token_repository.get(this_token, user_id=USER) is None
    assert await device_token_repository.list_active_since(USER, LONG_AGO) == [
        _push_token(USER, OTHER_PHONE)
    ]
    assert await device_token_repository.list_active_since(OTHER, LONG_AGO) == [
        _push_token(OTHER, THEIR_PHONE)
    ]


async def test_unlinking_a_phone_on_the_web_stops_its_pushes(phone: MobileDeviceDocument) -> None:
    await unlink_mobile_device(phone.id, AuthenticatedUser(user_id=USER))

    await _assert_only_this_phone_is_gone()


async def test_signing_out_on_the_phone_revokes_its_token_and_stops_its_pushes(
    phone: MobileDeviceDocument,
) -> None:
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/user/logout",
            "query_string": b"",
            "headers": [(b"authorization", f"Bearer {_bearer(USER, THIS_PHONE)}".encode())],
        }
    )

    signed_out = await logout(request, Response(), AuthenticatedUser(user_id=USER))

    assert signed_out.logout_url is None
    await _assert_only_this_phone_is_gone()


async def test_a_phone_no_longer_linked_has_nothing_left_to_end(
    phone: MobileDeviceDocument,
) -> None:
    assert await sign_out_phone(_bearer(USER, THIS_PHONE)) is True

    assert await sign_out_phone(_bearer(USER, THIS_PHONE)) is False
    assert await unlink_phone(phone.id, USER) is False


async def test_only_the_owner_can_unlink_a_phone(phone: MobileDeviceDocument) -> None:
    assert await unlink_phone(phone.id, OTHER) is False

    assert await _signed_in(USER, THIS_PHONE)
    assert _push_token(USER, THIS_PHONE) in await device_token_repository.list_active_since(
        USER, LONG_AGO
    )
