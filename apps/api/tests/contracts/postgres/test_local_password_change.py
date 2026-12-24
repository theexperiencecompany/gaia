"""A self-host password change on real Postgres: checked against the stored password, then swapped once."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from unittest.mock import AsyncMock

from fastapi import FastAPI
import httpx
import pytest
from tests.helpers import captured_wide_event

from app.api.v1.dependencies.oauth_dependencies import get_current_user
from app.api.v1.endpoints.auth_local import router as auth_router
from app.api.v1.middleware.rate_limiter import limiter
from app.constants.error_codes import INVALID_CREDENTIALS
from app.core.exception_handlers import register_exception_handlers
from app.db.repositories.local_credentials import local_credentials_repository
from app.db.repositories.users import UserRepository
from app.models.auth_models import LocalCredentialDocument
from app.models.user_models import AuthenticatedUser
from app.utils import local_auth_utils
from app.utils.password_hashing import verify_password

pytestmark = pytest.mark.usefixtures("pg_engine")

EMAIL = "admin@gaia.dev"
OLD = "correct horse battery staple"  # pragma: allowlist secret
SECRET = "s" * 64  # pragma: allowlist secret


@pytest.fixture(autouse=True)
def _auth_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(
        local_auth_utils, "existing_instance_secret", AsyncMock(return_value=SECRET)
    )
    monkeypatch.setattr(local_auth_utils, "_resolved_secret", SECRET)
    previous = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = previous


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    """Return a client signed in as the instance's only account."""
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(auth_router, prefix="/api/v1/auth")

    async def signed_in() -> AuthenticatedUser:
        user = await UserRepository().get_by_email(EMAIL)
        assert user is not None
        return AuthenticatedUser(user_id=user.id, email=EMAIL)

    app.dependency_overrides[get_current_user] = signed_in
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        signup = await http.post("/api/v1/auth/signup", json={"email": EMAIL, "password": OLD})
        assert signup.status_code == 201
        yield http


async def _stored() -> LocalCredentialDocument:
    user = await UserRepository().get_by_email(EMAIL)
    assert user is not None
    credential = await local_credentials_repository.get_by_user_id(user.id)
    assert credential is not None
    return credential


async def _change(client: httpx.AsyncClient, current: str, new: str) -> httpx.Response:
    return await client.patch(
        "/api/v1/auth/password", json={"current_password": current, "new_password": new}
    )


def _assert_refused(response: httpx.Response) -> None:
    assert response.status_code == 401
    body = response.json()
    assert (body["code"], body["message"]) == (INVALID_CREDENTIALS, "Current password is incorrect")


async def test_a_change_stores_the_new_password_and_keeps_the_caller_signed_in(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    issued: list[tuple[str, int]] = []
    real_issue = local_auth_utils.issue_session_token

    async def issue(user_id: str, version: int) -> str:
        issued.append((user_id, version))
        return await real_issue(user_id, version)

    monkeypatch.setattr("app.api.v1.endpoints.auth_local.issue_session_token", issue)
    async with captured_wide_event() as event:
        response = await _change(client, OLD, "a brand new password")

    stored = await _stored()
    assert response.status_code == 200
    assert response.headers["set-cookie"]
    assert issued == [(stored.user_id, 1)]
    assert stored.token_version == 1
    assert verify_password("a brand new password", stored.password_hash)
    assert event["audit"] == [{"msg": "password changed", "actor": stored.user_id}]


async def test_a_wrong_current_password_changes_nothing(client: httpx.AsyncClient) -> None:
    before = await _stored()
    async with captured_wide_event() as event:
        response = await _change(client, "not the password", "a brand new password")

    _assert_refused(response)
    assert await _stored() == before
    assert event["audit"] == [{"msg": "password change rejected", "actor": before.user_id}]


async def test_of_two_changes_at_once_one_wins_and_the_other_is_refused(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    both_read = asyncio.Barrier(2)
    real_read = local_credentials_repository.get_by_user_id

    async def read_together(user_id: str) -> LocalCredentialDocument | None:
        credential = await real_read(user_id)
        await both_read.wait()
        return credential

    with monkeypatch.context() as patched:
        patched.setattr(local_credentials_repository, "get_by_user_id", read_together)
        async with captured_wide_event() as event:
            first, second = await asyncio.gather(
                _change(client, OLD, "the first new password"),
                _change(client, OLD, "the second new password"),
            )

    winner, loser = (first, second) if first.status_code == 200 else (second, first)
    assert winner.status_code == 200
    _assert_refused(loser)
    stored = await _stored()
    assert stored.token_version == 1
    assert {(entry["msg"], entry["actor"]) for entry in event["audit"]} == {
        ("password changed", stored.user_id),
        ("password change rejected", stored.user_id),
    }
    kept = "the first new password" if winner is first else "the second new password"
    assert verify_password(kept, stored.password_hash)
