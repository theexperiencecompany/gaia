"""Self-host signup on real Postgres: an account's rows and the invite it spends commit together.

A refused or failed signup leaves no user row behind, because the user, its credential and the
invite redemption are one unit of work. A stand-in store cannot prove that, since nothing rolls
it back; these run the real router against the real tables.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
import hashlib
from unittest.mock import AsyncMock

from fastapi import FastAPI
import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.v1.endpoints.auth_local import router as auth_router
from app.api.v1.middleware.rate_limiter import limiter
from app.constants.auth import InstanceRole
from app.core.exception_handlers import register_exception_handlers
from app.db.repositories.local_credentials import LocalCredentialsRepository
from app.db.repositories.local_invites import LocalInvitesRepository
from app.db.repositories.users import UserRepository
from app.models.auth_models import LocalInviteDocument
from app.utils import local_auth_utils

pytestmark = pytest.mark.usefixtures("pg_engine")

PASSWORD = "correct horse battery staple"  # pragma: allowlist secret
SECRET = "s" * 64  # pragma: allowlist secret


@pytest.fixture(autouse=True)
def _signup_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Pin the instance secret and switch off the rate-limit bucket the racing requests would share."""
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
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(auth_router, prefix="/api/v1/auth")
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        yield http


async def _signup(
    client: httpx.AsyncClient, email: str, invite: str | None = None
) -> httpx.Response:
    body = {"email": email, "password": PASSWORD}
    if invite is not None:
        body["invite"] = invite
    return await client.post("/api/v1/auth/signup", json=body)


async def _accounts(engine: AsyncEngine) -> tuple[int, int]:
    """Count the users and auth_credentials rows."""
    statement = text("SELECT (SELECT count(*) FROM users), (SELECT count(*) FROM auth_credentials)")
    async with engine.connect() as connection:
        users, credentials = (await connection.execute(statement)).one()
    return int(users), int(credentials)


async def test_racing_first_signups_make_one_admin_and_leave_no_other_rows(
    client: httpx.AsyncClient, pg_engine: AsyncEngine
) -> None:
    responses = await asyncio.gather(*(_signup(client, f"racer{n}@gaia.dev") for n in range(5)))

    statuses = sorted(response.status_code for response in responses)
    assert statuses == [201, 403, 403, 403, 403]
    assert await _accounts(pg_engine) == (1, 1)
    admin = await LocalCredentialsRepository().get_admin()
    stored = await UserRepository().get(admin.user_id) if admin else None
    assert stored is not None and stored.role is InstanceRole.ADMIN


async def test_racing_signups_on_one_invite_leave_one_member_and_no_orphans(
    client: httpx.AsyncClient, pg_engine: AsyncEngine
) -> None:
    assert (await _signup(client, "admin@gaia.dev")).status_code == 201
    admin = await UserRepository().get_by_email("admin@gaia.dev")
    assert admin is not None
    token = "contested"
    await LocalInvitesRepository().create(
        LocalInviteDocument(
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            created_by=admin.id,
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
    )

    responses = await asyncio.gather(
        _signup(client, "first@gaia.dev", invite=token),
        _signup(client, "second@gaia.dev", invite=token),
    )

    assert sorted(response.status_code for response in responses) == [201, 403]
    members = [
        email
        for email in ("first@gaia.dev", "second@gaia.dev")
        if await UserRepository().get_by_email(email) is not None
    ]
    assert len(members) == 1
    assert await _accounts(pg_engine) == (2, 2)
