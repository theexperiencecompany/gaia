"""Unit tests for the email-code sign-in endpoints of the web and the desktop app."""

from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
from prometheus_client import REGISTRY
import pytest

from app.constants.auth import WOS_SESSION_MAX_AGE_SECONDS
from app.constants.error_codes import EMAIL_CODE_INVALID
from app.services.oauth.email_code import EmailCodeSignIn
from app.utils.errors import create_error

SEND = "/api/v1/oauth/login/email"
VERIFY = f"{SEND}/verify"
VERIFY_DESKTOP = f"{VERIFY}/desktop"
SERVICE = "app.api.v1.endpoints.email_code_login.email_code"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"


def _callbacks(outcome: str) -> float:
    labels = {"flow": "login", "outcome": outcome}
    return REGISTRY.get_sample_value("gaia_oauth_callback_total", labels) or 0.0


async def test_send_lowercases_the_address_and_answers_nothing(client: AsyncClient) -> None:
    with patch(f"{SERVICE}.send_code", AsyncMock()) as send:
        response = await client.post(SEND, json={"email": "Ana@Example.com"})
    assert (response.status_code, response.content) == (204, b"")
    send.assert_awaited_once_with("ana@example.com")


@pytest.mark.parametrize(
    ("path", "flow", "answer", "cookie"),
    [
        # A browser never sees its session; the app has to store it itself.
        (VERIFY, "web", {"is_new_user": True}, "sealed"),
        (VERIFY_DESKTOP, "desktop", {"token": "sealed", "is_new_user": True}, None),
    ],
)
async def test_verify_hands_over_the_session_and_counts_a_login(
    client: AsyncClient, path: str, flow: str, answer: dict[str, str | bool], cookie: str | None
) -> None:
    before = _callbacks("ok")
    signed_in = EmailCodeSignIn(token="sealed", user_id=USER_ID, is_new_user=True)
    with (
        patch(f"{SERVICE}.sign_in", AsyncMock(return_value=signed_in)) as sign_in,
        patch("app.api.v1.endpoints.email_code_login.log") as log,
    ):
        response = await client.post(path, json={"email": "ana@example.com", "code": "123456"})
    assert response.status_code == 200
    assert response.json() == answer
    assert response.cookies.get("wos_session") == cookie
    if cookie:
        [session] = [c for c in response.headers.get_list("set-cookie") if "wos_session" in c]
        assert "HttpOnly" in session
        assert f"Max-Age={WOS_SESSION_MAX_AGE_SECONDS}" in session
    sign_in.assert_awaited_once_with("ana@example.com", "123456")
    log.audit.assert_called_once_with(
        "login succeeded", actor=USER_ID, flow=flow, provider="magic_auth", is_new_user=True
    )
    assert _callbacks("ok") == before + 1


async def test_a_wrong_code_is_a_400_and_not_a_broken_login(client: AsyncClient) -> None:
    before = _callbacks("failed")
    refused = create_error("That code did not work.", status_code=400, code=EMAIL_CODE_INVALID)
    with patch(f"{SERVICE}.sign_in", AsyncMock(side_effect=refused)):
        response = await client.post(VERIFY, json={"email": "ana@example.com", "code": "000000"})
    assert (response.status_code, response.json()["code"]) == (400, EMAIL_CODE_INVALID)
    assert _callbacks("failed") == before


async def test_a_login_that_breaks_is_counted_as_failed(client: AsyncClient) -> None:
    before = _callbacks("failed")
    with patch(f"{SERVICE}.sign_in", AsyncMock(side_effect=ConnectionError("workos is down"))):
        response = await client.post(VERIFY, json={"email": "ana@example.com", "code": "123456"})
    assert response.status_code == 500
    assert _callbacks("failed") == before + 1


@pytest.mark.parametrize("code", ["12345", "1234567", "12345a", ""])
async def test_only_six_digits_reach_the_check(client: AsyncClient, code: str) -> None:
    with patch(f"{SERVICE}.sign_in", AsyncMock()) as sign_in:
        response = await client.post(VERIFY, json={"email": "ana@example.com", "code": code})
    assert response.status_code == 422
    sign_in.assert_not_awaited()
