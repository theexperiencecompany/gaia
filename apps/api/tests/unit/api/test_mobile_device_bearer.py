"""The auth middleware's phone branch: a linked phone's own bearer signs it in, until it is unlinked."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI, Request, Response
from httpx import ASGITransport, AsyncClient
import pytest

from app.api.v1.middleware import auth
from app.api.v1.middleware.auth import WorkOSAuthMiddleware, get_current_user
from app.config.settings import settings
from app.core.request_context import get_authenticated_user
from app.db.repositories.mobile_devices import mobile_devices_repository
from app.db.repositories.users import user_repository
from app.models.user_models import UserDocument
from app.services.turn_timings import TurnPhase, TurnStep, begin_turn_timings
from app.utils.mobile_device_tokens import hash_mobile_device_token

pytestmark = pytest.mark.unit

USER_ID = "507f1f77bcf86cd799439011"
TOKEN = "gmd_a-linked-phone"  # nosec B105 -- a made-up token
CLAIM_PATH = "/api/v1/mobile-auth/qr/claim"


@pytest.fixture(autouse=True)
def _no_dev_bypass(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "DEV_AUTH_BYPASS_EMAIL", None)


@pytest.fixture
def linked() -> Iterator[AsyncMock]:
    """Link the phone holding TOKEN to USER_ID, and any other token to nobody."""

    async def by_hash(token_hash: str) -> MagicMock | None:
        return MagicMock(user_id=USER_ID) if token_hash == hash_mobile_device_token(TOKEN) else None

    lookup = AsyncMock(side_effect=by_hash)
    owner = UserDocument.model_validate({"id": USER_ID, "email": "owner@example.com"})

    async def by_id(user_id: str) -> UserDocument | None:
        return owner if user_id == USER_ID else None

    with (
        patch.object(mobile_devices_repository, "get_by_token_hash", lookup),
        patch.object(user_repository, "get", AsyncMock(side_effect=by_id)),
    ):
        yield lookup


@pytest.fixture
def web_session() -> Iterator[AsyncMock]:
    with patch.object(
        auth, "authenticate_workos_session", AsyncMock(return_value=(None, None))
    ) as authenticate:
        yield authenticate


def _client() -> AsyncClient:
    app = FastAPI()

    @app.get("/api/v1/protected")
    @app.get(CLAIM_PATH)
    async def whoami(request: Request) -> dict[str, str | None]:
        user = get_current_user(request)
        context = get_authenticated_user()
        return {
            "user_id": user.user_id if user else None,
            "context_user": context.user_id if context else None,
        }

    app.add_middleware(WorkOSAuthMiddleware, workos_client=MagicMock())
    return AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test"
    )


async def test_a_linked_phones_token_signs_in_its_owner(
    linked: AsyncMock, web_session: AsyncMock
) -> None:
    async with _client() as client:
        response = await client.get(
            "/api/v1/protected", headers={"Authorization": f"Bearer {TOKEN}"}
        )

    assert response.json() == {"user_id": USER_ID, "context_user": USER_ID}
    # A phone's token is never offered to WorkOS as a web session.
    web_session.assert_not_awaited()


async def _request_after(token: str) -> Request:
    """Send one request with this bearer through the middleware and return it as the handler saw it."""
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/protected",
            "query_string": b"",
            "headers": [(b"authorization", f"Bearer {token}".encode())],
            "state": {},
        }
    )
    call_next = AsyncMock(return_value=Response())
    await WorkOSAuthMiddleware(FastAPI(), workos_client=MagicMock()).dispatch(request, call_next)
    call_next.assert_awaited_once_with(request)
    return request


async def test_the_handler_sees_a_linked_phone_as_a_normal_sign_in(linked: AsyncMock) -> None:
    timings = begin_turn_timings()

    state = (await _request_after(TOKEN)).state

    assert state.authenticated is True
    assert state.new_session is None
    assert state.user.auth_provider == "workos"
    assert state.user.dev_bypass is False
    assert list(timings.steps) == [(TurnPhase.INGRESS, TurnStep.AUTH)]


async def test_the_handler_sees_an_unlinked_phone_as_signed_out(linked: AsyncMock) -> None:
    state = (await _request_after("gmd_unlinked")).state

    assert state.user is None
    assert state.authenticated is False
    assert state.new_session is None


async def test_an_unlinked_phones_token_signs_in_nobody(
    linked: AsyncMock, web_session: AsyncMock
) -> None:
    async with _client() as client:
        response = await client.get(
            "/api/v1/protected", headers={"Authorization": "Bearer gmd_unlinked"}
        )

    assert response.json() == {"user_id": None, "context_user": None}
    web_session.assert_not_awaited()


@pytest.mark.parametrize("header", [f"Basic {TOKEN}", TOKEN, "Bearer sealed-web-session"])
async def test_anything_but_a_phones_bearer_is_left_to_the_web_session(
    linked: AsyncMock, web_session: AsyncMock, header: str
) -> None:
    async with _client() as client:
        response = await client.get("/api/v1/protected", headers={"Authorization": header})

    assert response.json()["user_id"] is None
    linked.assert_not_awaited()


async def test_claiming_a_code_asks_for_no_sign_in(
    linked: AsyncMock, web_session: AsyncMock
) -> None:
    """The phone has no account yet: the one-time code is what authenticates it."""
    async with _client() as client:
        response = await client.get(CLAIM_PATH, headers={"Authorization": f"Bearer {TOKEN}"})

    assert response.status_code == 200
    linked.assert_not_awaited()
