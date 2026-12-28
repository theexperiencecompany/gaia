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
from tests.helpers import captured_wide_event

from app.api.v1.endpoints.auth_local import router as auth_router
from app.api.v1.middleware.rate_limiter import limiter
from app.config.settings import settings
from app.constants.auth import AUDIT_ACTOR_UNAUTHENTICATED, REGISTRATION_SETTINGS_KEY, InstanceRole
from app.core.exception_handlers import register_exception_handlers
from app.db.repositories.instance_settings import instance_settings_repository
from app.db.repositories.local_credentials import (
    LocalCredentialsRepository,
    local_credentials_repository,
)
from app.db.repositories.local_invites import LocalInvitesRepository
from app.db.repositories.users import UserRepository
from app.models.auth_models import LocalInviteDocument
from app.utils import local_auth_utils

pytestmark = pytest.mark.usefixtures("pg_engine")

PASSWORD = "correct horse battery staple"  # pragma: allowlist secret
SECRET = "s" * 64  # pragma: allowlist secret
SETUP_TOKEN = "ab" * 32  # pragma: allowlist secret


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


async def _signup_with_audit(
    client: httpx.AsyncClient,
    email: str,
    name: str | None = None,
    setup_token: str | None = None,
) -> tuple[httpx.Response, list[dict[str, object]]]:
    """Sign up inside a wide-event boundary and return the response with the audit trail it left."""
    body = {"email": email, "password": PASSWORD}
    if name is not None:
        body["name"] = name
    if setup_token is not None:
        body["setup_token"] = setup_token
    async with captured_wide_event() as live:
        response = await client.post("/api/v1/auth/signup", json=body)
        audit = list(live.get("audit", []))
    return response, audit


def _closed_audit(email: str) -> list[dict[str, object]]:
    return [
        {
            "msg": "signup rejected — registration closed",
            "actor": AUDIT_ACTOR_UNAUTHENTICATED,
            "email": email,
        }
    ]


async def _open_registration() -> None:
    await instance_settings_repository.set_value(REGISTRATION_SETTINGS_KEY, {"policy": "open"})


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


async def test_the_first_signup_stores_an_admin_under_the_name_it_gave(
    client: httpx.AsyncClient,
) -> None:
    await _signup_with_audit(client, "ada@gaia.dev", name="Ada Lovelace")

    stored = await UserRepository().get_by_email("ada@gaia.dev")
    assert stored is not None
    assert (stored.name, stored.role) == ("Ada Lovelace", InstanceRole.ADMIN)


async def test_a_member_signup_stores_a_member_under_the_name_it_gave(
    client: httpx.AsyncClient,
) -> None:
    assert (await _signup(client, "admin@gaia.dev")).status_code == 201
    await _open_registration()

    response, _ = await _signup_with_audit(client, "grace@gaia.dev", name="Grace Hopper")

    assert response.status_code == 201
    stored = await UserRepository().get_by_email("grace@gaia.dev")
    assert stored is not None
    assert (stored.name, stored.role) == ("Grace Hopper", InstanceRole.MEMBER)


async def test_a_signup_on_a_closed_instance_audits_the_refused_email(
    client: httpx.AsyncClient,
) -> None:
    assert (await _signup(client, "admin@gaia.dev")).status_code == 201

    response, audit = await _signup_with_audit(client, "stranger@gaia.dev")

    assert response.status_code == 403
    assert audit == _closed_audit("stranger@gaia.dev")


async def test_losing_the_admin_claim_audits_the_refused_email(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (await _signup(client, "admin@gaia.dev")).status_code == 201
    monkeypatch.setattr(local_credentials_repository, "admin_exists", AsyncMock(return_value=False))

    response, audit = await _signup_with_audit(client, "loser@gaia.dev")

    assert response.status_code == 403
    assert audit == _closed_audit("loser@gaia.dev")


@pytest.fixture
def _asks_for_the_setup_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ENV", "selfhost")
    monkeypatch.setattr(settings, "AUTH_MODE", "local")
    monkeypatch.setattr(settings, "SETUP_TOKEN", SETUP_TOKEN)


@pytest.mark.usefixtures("_asks_for_the_setup_token")
@pytest.mark.parametrize(
    ("configured", "presented", "message"),
    [
        (SETUP_TOKEN, None, "That setup token doesn't match this server's SETUP_TOKEN"),
        (SETUP_TOKEN, "cd" * 32, "That setup token doesn't match this server's SETUP_TOKEN"),
        (
            None,
            SETUP_TOKEN,
            "Set SETUP_TOKEN in this server's settings and start GAIA again to create the first account",
        ),
    ],
)
async def test_a_first_signup_without_the_setup_token_is_audited_and_leaves_no_rows(
    client: httpx.AsyncClient,
    pg_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    configured: str | None,
    presented: str | None,
    message: str,
) -> None:
    monkeypatch.setattr(settings, "SETUP_TOKEN", configured)

    response, audit = await _signup_with_audit(client, "first@gaia.dev", setup_token=presented)

    assert response.status_code == 403
    assert response.json()["code"] == "setup_token_invalid"
    assert response.json()["message"] == message
    assert audit == [
        {
            "msg": "first signup rejected — setup token",
            "actor": AUDIT_ACTOR_UNAUTHENTICATED,
            "email": "first@gaia.dev",
        }
    ]
    assert await _accounts(pg_engine) == (0, 0)


@pytest.mark.usefixtures("_asks_for_the_setup_token")
async def test_only_the_first_account_is_asked_for_the_setup_token(
    client: httpx.AsyncClient, pg_engine: AsyncEngine
) -> None:
    owner, _ = await _signup_with_audit(client, "owner@gaia.dev", setup_token=SETUP_TOKEN)
    await _open_registration()

    assert owner.status_code == 201
    assert (await _signup(client, "member@gaia.dev")).status_code == 201
    assert await _accounts(pg_engine) == (2, 2)
