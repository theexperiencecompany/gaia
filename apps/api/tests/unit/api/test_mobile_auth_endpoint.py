"""QR sign-in for the phone: what the code holds, what a claim returns, and how it fails."""

import json
from unittest.mock import AsyncMock, patch

from fakeredis.aioredis import FakeRedis
from httpx import AsyncClient
import pytest

from app.constants.auth import WOS_SESSION_COOKIE
from app.utils.mobile_device_tokens import hash_mobile_device_token, is_mobile_device_token

pytestmark = pytest.mark.unit

_QR_URL = "/api/v1/mobile-auth/qr"
_CLAIM_URL = "/api/v1/mobile-auth/qr/claim"
_RECORD_LINK = "app.api.v1.endpoints.mobile_auth.mobile_devices_repository.record_link"
_WEB_SESSION = "sealed-web-session"
_PHONE = {"device_id": "install-1", "device_name": "Test iPhone", "platform": "ios"}


async def _new_code(client: AsyncClient) -> str:
    response = await client.post(
        _QR_URL, headers={"Cookie": f"{WOS_SESSION_COOKIE}={_WEB_SESSION}"}
    )
    assert response.status_code == 200
    return str(response.json()["code"])


class TestQrSignIn:
    async def test_the_stored_code_never_holds_the_web_session(
        self, client: AsyncClient, fake_redis: FakeRedis
    ) -> None:
        await _new_code(client)

        [key] = await fake_redis.keys("mobile_qr_login:*")
        assert _WEB_SESSION not in json.dumps(str(await fake_redis.get(key)))

    async def test_a_claim_returns_the_token_whose_hash_was_linked(
        self, client: AsyncClient, fake_redis: FakeRedis
    ) -> None:
        code = await _new_code(client)

        with patch(_RECORD_LINK, AsyncMock()) as record_link:
            response = await client.post(_CLAIM_URL, json={"code": code, **_PHONE})

        assert response.status_code == 200
        token = response.json()["token"]
        assert is_mobile_device_token(token)
        assert record_link.await_args.args[0].token_hash == hash_mobile_device_token(token)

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

    async def test_a_phone_that_does_not_identify_itself_is_refused(
        self, client: AsyncClient, fake_redis: FakeRedis
    ) -> None:
        response = await client.post(_CLAIM_URL, json={"code": await _new_code(client)})

        assert response.status_code == 422
