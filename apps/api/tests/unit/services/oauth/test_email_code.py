"""Unit tests for email-code sign-in: what one address may be sent, guess and get back."""

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet
import fakeredis.aioredis
import httpx
import pytest
from workos.exceptions import BadRequestException
from workos.session import Session

from app.config.settings import settings
from app.constants.auth import (
    EMAIL_CODE_MAX_ATTEMPTS,
    EMAIL_CODE_MAX_SENDS,
    EMAIL_CODE_SEND_WINDOW_SECONDS,
    EMAIL_CODE_TTL_SECONDS,
)
from app.constants.error_codes import EMAIL_CODE_INVALID, EMAIL_CODE_LIMIT
from app.services.oauth import email_code
from app.utils.errors import AppError

EMAIL = "ana@example.com"
OTHER = "ben@example.com"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
PICTURE = "https://pictures.example.com/ana.png"
COOKIE_PASSWORD = Fernet.generate_key().decode()
SESSION = {"access_token": "access", "refresh_token": "refresh", "user": {"email": EMAIL}}


def _wrong_code() -> BadRequestException:
    body = {"code": "invalid_one_time_code", "message": f"Invalid one-time code for '{EMAIL}'"}
    return BadRequestException(httpx.Response(400), body)


@pytest.fixture
def workos() -> Iterator[AsyncMock]:
    """WorkOS's user management, where every code is right until a test says otherwise."""
    user_management = AsyncMock()
    user_management.authenticate_with_magic_auth.return_value = SimpleNamespace(
        user=SimpleNamespace(
            first_name="Ana", last_name=None, email=EMAIL, profile_picture_url=PICTURE
        ),
        authentication_method="MagicAuth",
        # Only the JSON form of a session can be sealed.
        model_dump=lambda mode: {"json": SESSION}[mode],
    )
    with (
        patch.object(
            email_code,
            "get_async_workos_client",
            return_value=SimpleNamespace(user_management=user_management),
        ),
        patch.object(settings, "WORKOS_COOKIE_PASSWORD", COOKIE_PASSWORD),
    ):
        yield user_management


@pytest.fixture
def store() -> Iterator[AsyncMock]:
    with patch.object(
        email_code, "store_user_info", AsyncMock(return_value=(USER_ID, True))
    ) as mock:
        yield mock


@pytest.mark.usefixtures("fake_redis")
class TestSendCode:
    async def test_mails_only_so_many_codes_to_one_address(self, workos: AsyncMock) -> None:
        for _ in range(EMAIL_CODE_MAX_SENDS):
            await email_code.send_code(EMAIL)
        with pytest.raises(AppError) as refused:
            await email_code.send_code(EMAIL)

        assert (refused.value.status_code, refused.value.code) == (429, EMAIL_CODE_LIMIT)
        assert refused.value.message == (
            "Too many codes sent to this email. Try again in an hour, or use Google."
        )
        assert workos.create_magic_auth.await_count == EMAIL_CODE_MAX_SENDS
        # Another address is not held to it.
        await email_code.send_code(OTHER)
        workos.create_magic_auth.assert_awaited_with(email=OTHER)

    @pytest.mark.usefixtures("workos")
    async def test_the_count_opens_again_after_the_window(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        await email_code.send_code(EMAIL)
        await email_code.send_code(EMAIL)
        [key] = await fake_redis.keys("email_code_sends:*")
        assert 0 < await fake_redis.ttl(key) <= EMAIL_CODE_SEND_WINDOW_SECONDS

    @pytest.mark.usefixtures("workos")
    async def test_keys_never_hold_the_address(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        await email_code.send_code(EMAIL)
        assert all(EMAIL not in key for key in await fake_redis.keys("*"))


@pytest.mark.usefixtures("fake_redis")
class TestSignIn:
    async def test_returns_the_sealed_session_and_says_the_account_is_new(
        self, workos: AsyncMock, store: AsyncMock
    ) -> None:
        signed_in = await email_code.sign_in(EMAIL, "123456")

        assert (signed_in.user_id, signed_in.is_new_user) == (USER_ID, True)
        assert Session.unseal_data(signed_in.token, COOKIE_PASSWORD) == SESSION
        workos.authenticate_with_magic_auth.assert_awaited_once_with(code="123456", email=EMAIL)
        store.assert_awaited_once_with("Ana", EMAIL, PICTURE, auth_method="MagicAuth")

    async def test_an_address_with_no_name_gets_an_account_with_none(
        self, workos: AsyncMock, store: AsyncMock
    ) -> None:
        workos.authenticate_with_magic_auth.return_value.user.first_name = None
        await email_code.sign_in(EMAIL, "123456")
        store.assert_awaited_once_with("", EMAIL, PICTURE, auth_method="MagicAuth")

    @pytest.mark.usefixtures("workos", "store")
    async def test_a_missing_cookie_password_is_named(self) -> None:
        with (
            patch.object(settings, "WORKOS_COOKIE_PASSWORD", None),
            pytest.raises(RuntimeError, match=r"^WORKOS_COOKIE_PASSWORD\b"),
        ):
            await email_code.sign_in(EMAIL, "123456")

    async def test_a_wrong_code_is_refused_without_an_account(
        self, workos: AsyncMock, store: AsyncMock
    ) -> None:
        workos.authenticate_with_magic_auth.side_effect = _wrong_code()
        with pytest.raises(AppError) as refused:
            await email_code.sign_in(EMAIL, "000000")

        assert (refused.value.status_code, refused.value.code) == (400, EMAIL_CODE_INVALID)
        assert refused.value.message == "That code did not work. Check it, or ask for a new one."
        assert refused.value.meta == {"workos_code": "invalid_one_time_code"}
        assert refused.value.__cause__ is None
        store.assert_not_awaited()

    @pytest.mark.usefixtures("store")
    async def test_the_right_code_is_refused_after_too_many_guesses(
        self, workos: AsyncMock, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        workos.authenticate_with_magic_auth.side_effect = _wrong_code()
        for _ in range(EMAIL_CODE_MAX_ATTEMPTS):
            with pytest.raises(AppError):
                await email_code.sign_in(EMAIL, "000000")
        [key] = await fake_redis.keys("email_code_attempts:*")
        assert 0 < await fake_redis.ttl(key) <= EMAIL_CODE_TTL_SECONDS

        workos.authenticate_with_magic_auth.side_effect = None
        with pytest.raises(AppError) as refused:
            await email_code.sign_in(EMAIL, "123456")
        assert refused.value.code == EMAIL_CODE_INVALID
        assert workos.authenticate_with_magic_auth.await_count == EMAIL_CODE_MAX_ATTEMPTS

        # A fresh code is a fresh start.
        await email_code.send_code(EMAIL)
        assert (await email_code.sign_in(EMAIL, "123456")).user_id == USER_ID
