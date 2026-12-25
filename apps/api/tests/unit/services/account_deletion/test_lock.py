"""A locked account: no route answers it but its own few, and nothing runs, fires or is sent for it."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import WebSocketException
from fastapi.routing import iter_route_contexts
from httpx import ASGITransport, AsyncClient
import pytest
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.v1.dependencies import oauth_dependencies as auth
from app.api.v1.dependencies.oauth_dependencies import get_current_user
from app.api.v1.middleware.entitlement import EntitlementMiddleware
from app.constants.error_codes import ACCOUNT_BEING_DELETED
from app.constants.notifications import NotificationChannel
from app.models.user_models import AccountDeletionState, AuthenticatedUser, UserDocument
from app.services.links import service as links
from app.services.links.access import LinkDenial
from app.services.notification.orchestrator import NotificationOrchestrator
from app.services.nurture import service as nurture
from app.utils import auth_utils
from app.utils.auth_utils import build_user_context
from app.utils.errors import AppError
from app.workers.tasks import user_tasks
from tests.conftest import _create_test_app
from tests.helpers import last_await

UID = "507f1f77bcf86cd799439011"
ERASED = datetime(2026, 12, 7, 9, tzinfo=UTC)
LEAVING = UserDocument(
    id=UID,
    email="mira@example.com",
    name="Mira",
    timezone="UTC",
    created_at=datetime(2026, 11, 20, tzinfo=UTC),
    deletion=AccountDeletionState(erase_after=ERASED),
)
SIGNED_IN = build_user_context(LEAVING, auth_provider="workos")

#: Every route a locked account still reaches: seeing the lock, restoring, asking again and leaving.
OPEN = {
    ("GET", "/api/v1/user/me"),
    ("GET", "/api/v1/user/deletion"),
    ("POST", "/api/v1/user/deletion"),
    ("DELETE", "/api/v1/user/deletion"),
    ("POST", "/api/v1/user/logout"),
    # The last step of signing in on a phone: refused, a new phone could never show Restore.
    ("POST", "/api/v1/mobile-auth/link"),
}

pytestmark = pytest.mark.unit


@pytest.fixture
def leaving(account_owner: AsyncMock) -> AsyncMock:
    account_owner.side_effect = {UID: LEAVING}.get
    return account_owner


class _SignedIn(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        request.state.user = SIGNED_IN
        request.state.authenticated = True
        return await call_next(request)


@pytest.fixture(scope="module")
def locked_app() -> FastAPI:
    app = _create_test_app()
    app.dependency_overrides.clear()
    app.add_middleware(EntitlementMiddleware)
    app.add_middleware(_SignedIn)
    return app


@pytest.fixture
async def client(locked_app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=locked_app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:  # NOSONAR
        yield ac


def _guarded_routes(app: FastAPI) -> list[tuple[str, str]]:
    """Every (method, path) whose handler needs a signed-in user, by its dependency tree."""

    def needs_user(dependant) -> bool:
        return any(
            dep.call is auth.get_account_holder or needs_user(dep) for dep in dependant.dependencies
        )

    return [
        (method, context.path.replace("{", "").replace("}", ""))
        for context in iter_route_contexts(app.routes)
        if context.path is not None and hasattr(context.original_route, "dependant")
        if needs_user(context.original_route.dependant)
        for method in sorted(context.methods or ())
        if method != "HEAD"
    ]


def _request(**state: object) -> Request:
    return Request({"type": "http", "headers": [], "state": state})


async def test_every_signed_in_route_refuses_a_locked_account(
    locked_app: FastAPI, client: AsyncClient
) -> None:
    routes = _guarded_routes(locked_app)
    assert len(routes) > 150
    answered: list[tuple[str, str, int]] = []
    for method, path in routes:
        if (method, path) in OPEN:
            continue
        response = await client.request(method, path)
        if response.status_code != 403 or response.json()["code"] != ACCOUNT_BEING_DELETED:
            answered.append((method, path, response.status_code))

    assert answered == []


async def test_the_open_routes_exist(locked_app: FastAPI) -> None:
    assert set(_guarded_routes(locked_app)) >= OPEN


async def test_a_locked_person_signs_in_on_a_new_phone(client: AsyncClient) -> None:
    phone = {
        "device_id": "install-2",
        "device_name": "Mira's phone",
        "device_model": "iPhone 15",
        "platform": "ios",
        "os_version": "19",
    }
    with patch(
        "app.api.v1.endpoints.mobile_auth.mobile_devices_repository.record_link", AsyncMock()
    ) as linked:
        response = await client.post("/api/v1/mobile-auth/link", json=phone)

    assert response.status_code == 200
    assert last_await(linked).args[0].user_id == UID


async def test_a_public_route_sees_a_locked_account_as_a_visitor() -> None:
    assert await auth.get_optional_user(_request(authenticated=True, user=SIGNED_IN)) is None


async def test_no_socket_opens_for_a_locked_account() -> None:
    with pytest.raises(WebSocketException, match=": account is being deleted$"):
        auth._require_ws_user_id(SIGNED_IN)


async def test_a_chat_account_of_a_locked_account_reads_as_unlinked() -> None:
    with patch.object(
        auth_utils.user_repository, "get_by_platform_id", AsyncMock(return_value=LEAVING)
    ):
        assert await auth_utils.resolve_bot_user("telegram", "tg-1") is None


@pytest.mark.usefixtures("leaving")
class TestNothingReachesThem:
    async def test_a_notification_reaches_the_inbox_alone(self) -> None:
        request = MagicMock(user_id=UID, channels=[])
        channels, target = await NotificationOrchestrator({})._route(request)
        assert (channels, target) == ([NotificationChannel.INAPP], None)

    async def test_a_shared_link_stops_opening(self) -> None:
        link = MagicMock(user_id=UID)
        with patch.object(links, "evaluate", return_value=MagicMock()):
            assert await links._decide(link, MagicMock()) is LinkDenial.TARGET_DELETED


async def test_no_nurture_or_inactivity_email_goes_out() -> None:
    with (
        patch.object(nurture, "is_within_local_daytime", return_value=True),
        patch.object(nurture, "_send_step", AsyncMock()) as send,
        patch.object(nurture.user_repository, "record_nurture_step", AsyncMock()),
    ):
        assert await nurture._process_user(LEAVING, datetime.now(UTC)) is False
    send.assert_not_awaited()
    assert user_tasks._should_send_inactive_email(LEAVING, datetime.now(UTC)) is False


async def test_the_refusal_says_how_to_get_the_account_back() -> None:
    with pytest.raises(AppError) as refused:
        await get_current_user(SIGNED_IN)
    assert refused.value.status_code == 403
    assert refused.value.to_dict() == {
        "message": "This account is being deleted",
        "fix": "Restore it to use GAIA again",
        "code": ACCOUNT_BEING_DELETED,
    }


async def test_a_public_route_knows_an_open_account_and_a_stranger() -> None:
    user = AuthenticatedUser(user_id=UID)
    assert await auth.get_optional_user(_request(authenticated=True, user=user)) is user
    assert await auth.get_optional_user(_request(authenticated=False)) is None


async def test_an_open_account_is_let_through() -> None:
    user = AuthenticatedUser(user_id=UID)
    assert await get_current_user(user) is user


async def test_nobody_signed_in_is_a_401_not_a_403() -> None:
    with pytest.raises(HTTPException) as refused:
        await auth.get_account_holder(_request(authenticated=False))
    assert refused.value.status_code == 401
