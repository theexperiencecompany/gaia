"""QR sign-in for the phone: what the code holds, what a claim returns, and how it fails."""

import json
from unittest.mock import AsyncMock, call, patch

from fakeredis.aioredis import FakeRedis
from httpx import AsyncClient, Response
import pytest

from app.api.v1.endpoints.mobile_auth import (
    QR_TTL_SECONDS,
    PhoneIdentity,
    QrClaimRequest,
    claim_qr_login,
    create_qr_login,
    link_signed_in_phone,
    unlink_mobile_device,
)
from app.api.v1.middleware.entitlement_allowlist import is_free_path
from app.constants.auth import WOS_SESSION_COOKIE
from app.models.device_token_models import PlatformType
from app.models.mobile_device_models import MobileDeviceLink
from app.utils.mobile_device_tokens import hash_mobile_device_token, is_mobile_device_token
from tests.conftest import FAKE_USER
from tests.helpers import captured_wide_event, last_await

pytestmark = pytest.mark.unit

_QR_URL = "/api/v1/mobile-auth/qr"
_CLAIM_URL = "/api/v1/mobile-auth/qr/claim"
_RECORD_LINK = "app.api.v1.endpoints.mobile_auth.mobile_devices_repository.record_link"
_LINK_URL = "/api/v1/mobile-auth/link"
_AUDIT = "app.api.v1.endpoints.mobile_auth.log.audit"
_UNLINK = "app.api.v1.endpoints.mobile_auth.unlink_phone"
_WEB_SESSION = "sealed-web-session"
_PHONE = {"device_id": "install-1", "device_name": "Test iPhone", "platform": "ios"}
# 24 random bytes in unpadded base64.
_CODE_LENGTH = 32


async def _new_code(client: AsyncClient) -> str:
    response = await client.post(
        _QR_URL, headers={"Cookie": f"{WOS_SESSION_COOKIE}={_WEB_SESSION}"}
    )
    assert response.status_code == 200
    return str(response.json()["code"])


def _refusal(response: Response) -> dict[str, str]:
    body = response.json()
    return {"code": body["code"], "message": body["message"]}


class TestQrSignIn:
    async def test_the_stored_code_never_holds_the_web_session(
        self, client: AsyncClient, fake_redis: FakeRedis
    ) -> None:
        await _new_code(client)

        [key] = await fake_redis.keys("mobile_qr_login:*")
        assert _WEB_SESSION not in json.dumps(str(await fake_redis.get(key)))

    async def test_a_code_is_24_random_bytes_and_lives_two_minutes(
        self, client: AsyncClient, fake_redis: FakeRedis
    ) -> None:
        code = await _new_code(client)

        assert len(code) == _CODE_LENGTH
        [key] = await fake_redis.keys("mobile_qr_login:*")
        assert 0 < await fake_redis.ttl(key) <= QR_TTL_SECONDS

    @pytest.mark.parametrize(
        ("profile", "shown"),
        [
            (
                {"name": "Sam Rivera", "email": "sam@example.test", "picture": "https://p.test/s"},
                {"name": "Sam Rivera", "email": "sam@example.test", "picture": "https://p.test/s"},
            ),
            (
                {"name": None, "email": None, "picture": None},
                {"name": "", "email": "", "picture": None},
            ),
        ],
    )
    async def test_the_phone_is_told_who_it_signed_in_as(
        self,
        fake_redis: FakeRedis,
        profile: dict[str, str | None],
        shown: dict[str, str | None],
    ) -> None:
        minted = await create_qr_login(FAKE_USER.model_copy(update=profile))

        with patch(_RECORD_LINK, AsyncMock()):
            claimed = await claim_qr_login(
                QrClaimRequest.model_validate({"code": minted.code, **_PHONE})
            )

        assert claimed.user.model_dump() == {"user_id": FAKE_USER.user_id, **shown}

    async def test_the_link_holds_everything_the_phone_said_about_itself(
        self, client: AsyncClient, fake_redis: FakeRedis
    ) -> None:
        phone = {
            "device_id": "install-2",
            "device_name": "Work phone",
            "device_model": "Pixel 9",
            "platform": "android",
            "os_version": "17",
        }
        code = await _new_code(client)

        with patch(_RECORD_LINK, AsyncMock()) as record_link:
            response = await client.post(_CLAIM_URL, json={"code": code, **phone})

        assert last_await(record_link).args[0] == MobileDeviceLink(
            user_id=FAKE_USER.user_id,
            device_id="install-2",
            name="Work phone",
            model="Pixel 9",
            platform=PlatformType.ANDROID,
            os_version="17",
            token_hash=hash_mobile_device_token(response.json()["token"]),
        )

    async def test_minting_and_claiming_name_the_account_in_the_log(
        self, fake_redis: FakeRedis
    ) -> None:
        async with captured_wide_event() as minting:
            minted = await create_qr_login(FAKE_USER)
            mint_event = dict(minting)
        with patch(_RECORD_LINK, AsyncMock()):
            async with captured_wide_event() as claiming:
                await claim_qr_login(QrClaimRequest.model_validate({"code": minted.code, **_PHONE}))
                claim_event = dict(claiming)

        account = {"id": FAKE_USER.user_id}
        assert (mint_event["operation"], mint_event["user"]) == ("mobile_qr_create", account)
        assert (claim_event["operation"], claim_event["user"]) == ("mobile_qr_claim", account)
        assert mint_event["audit"] == [
            {"msg": "mobile sign-in code issued", "actor": FAKE_USER.user_id}
        ]
        assert claim_event["audit"] == [
            {
                "msg": "phone linked",
                "actor": FAKE_USER.user_id,
                "resource": _PHONE["device_id"],
                "mode": "qr",
            }
        ]

    async def test_a_claim_returns_the_token_whose_hash_was_linked(
        self, client: AsyncClient, fake_redis: FakeRedis
    ) -> None:
        code = await _new_code(client)

        with patch(_RECORD_LINK, AsyncMock()) as record_link:
            response = await client.post(_CLAIM_URL, json={"code": code, **_PHONE})

        assert response.status_code == 200
        token = response.json()["token"]
        assert is_mobile_device_token(token)
        assert last_await(record_link).args[0].token_hash == hash_mobile_device_token(token)

    async def test_a_phone_that_could_not_be_linked_gets_no_credential(
        self, client: AsyncClient, fake_redis: FakeRedis
    ) -> None:
        code = await _new_code(client)

        with patch(_RECORD_LINK, AsyncMock(side_effect=ConnectionError("db down"))):
            response = await client.post(_CLAIM_URL, json={"code": code, **_PHONE})

        assert response.status_code == 500
        assert _WEB_SESSION not in response.text

    async def test_a_code_signs_in_one_phone_only(
        self, client: AsyncClient, fake_redis: FakeRedis
    ) -> None:
        code = await _new_code(client)

        with patch(_RECORD_LINK, AsyncMock()):
            first = await client.post(_CLAIM_URL, json={"code": code, **_PHONE})
            second = await client.post(_CLAIM_URL, json={"code": code, **_PHONE})

        assert (first.status_code, second.status_code) == (200, 410)
        assert _refusal(second) == {
            "code": "qr_code_expired",
            "message": "This QR code has expired or was already used. "
            "Refresh it on the web and scan again.",
        }

    async def test_a_phone_that_does_not_identify_itself_is_refused(
        self, client: AsyncClient, fake_redis: FakeRedis
    ) -> None:
        response = await client.post(_CLAIM_URL, json={"code": await _new_code(client)})

        assert response.status_code == 422


class TestUnlink:
    async def test_the_owner_unlinks_their_phone_and_the_log_names_both(self) -> None:
        with patch(_UNLINK, AsyncMock(return_value=True)) as unlink:
            async with captured_wide_event() as live:
                unlinked = await unlink_mobile_device("phone-1", FAKE_USER)
                event = dict(live)

        assert unlinked.ok is True
        unlink.assert_awaited_once_with("phone-1", FAKE_USER.user_id)
        assert (event["operation"], event["device_id"]) == ("mobile_device_unlink", "phone-1")
        assert event["user"] == {"id": FAKE_USER.user_id}

    async def test_a_phone_that_is_not_theirs_is_not_found(self, client: AsyncClient) -> None:
        with patch(_UNLINK, AsyncMock(return_value=False)):
            response = await client.delete("/api/v1/mobile-auth/devices/phone-1")

        assert response.status_code == 404
        assert _refusal(response) == {
            "code": "device_not_found",
            "message": "That device is not linked to this account.",
        }


class TestLinkSignedInPhone:
    """A phone signed in with Apple or Google trades that session for a token of its own."""

    async def test_it_gets_its_own_token_and_joins_the_linked_phones(
        self, client: AsyncClient
    ) -> None:
        with patch(_RECORD_LINK, AsyncMock()) as record_link:
            response = await client.post(_LINK_URL, json={**_PHONE, "device_model": "iPhone 17"})

        assert response.status_code == 200
        token = response.json()["token"]
        assert is_mobile_device_token(token)
        assert last_await(record_link).args[0] == MobileDeviceLink(
            user_id=FAKE_USER.user_id,
            device_id="install-1",
            name="Test iPhone",
            model="iPhone 17",
            platform=PlatformType.IOS,
            token_hash=hash_mobile_device_token(token),
        )

    async def test_a_phone_that_does_not_identify_itself_is_refused(
        self, client: AsyncClient
    ) -> None:
        with patch(_RECORD_LINK, AsyncMock()) as record_link:
            response = await client.post(_LINK_URL, json={})

        assert response.status_code == 422
        record_link.assert_not_awaited()

    async def test_no_one_signed_in_links_nothing(self, unauthed_client: AsyncClient) -> None:
        response = await unauthed_client.post(_LINK_URL, json=_PHONE)

        assert response.status_code == 401

    async def test_the_log_names_the_account_and_never_the_token(self) -> None:
        with patch(_RECORD_LINK, AsyncMock()):
            async with captured_wide_event() as live:
                linked = await link_signed_in_phone(PhoneIdentity.model_validate(_PHONE), FAKE_USER)
                event = dict(live)

        assert (event["operation"], event["user"]) == (
            "mobile_phone_link",
            {"id": FAKE_USER.user_id},
        )
        assert linked.token not in str(event)

    async def test_every_linked_phone_leaves_an_audit_record(self, fake_redis: FakeRedis) -> None:
        minted = await create_qr_login(FAKE_USER)
        with patch(_RECORD_LINK, AsyncMock()), patch(_AUDIT) as audit:
            await claim_qr_login(QrClaimRequest.model_validate({"code": minted.code, **_PHONE}))
            await link_signed_in_phone(PhoneIdentity.model_validate(_PHONE), FAKE_USER)

        assert audit.call_args_list == [
            call("phone linked", actor=FAKE_USER.user_id, resource=_PHONE["device_id"], mode="qr"),
            call(
                "phone linked",
                actor=FAKE_USER.user_id,
                resource=_PHONE["device_id"],
                mode="provider",
            ),
        ]

    async def test_an_account_without_a_plan_can_still_sign_in_on_a_phone(self) -> None:
        """The link is part of signing in, and the wall itself is shown to someone signed in."""
        assert is_free_path(_LINK_URL)
