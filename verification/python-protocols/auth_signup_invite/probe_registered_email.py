"""Rule auth.invite_single_use, third clause: an email already registered is refused before its invite is spent.

Run from the repo root, under `bash scripts/ci/test-services.sh exec --`:
  uv run --frozen --package gaia --group verification python verification/python-protocols/auth_signup_invite/probe_registered_email.py
Real: the signup endpoint function, admit_member, redeem_admission, the repositories and a migrated Postgres.
"""

import asyncio
from pathlib import Path
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[3] / "apps" / "api"))
sys.path.insert(0, str(HERE.parents[1]))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

# isort: split
from fastapi import HTTPException
from harness.interleave import Scheduler
from harness.postgres import gated_postgres
from starlette.requests import Request

from app.api.v1.endpoints import auth_local
from app.api.v1.middleware.rate_limiter import limiter
from app.models.auth_models import SignupRequest
from app.services import members_service

REQUEST = Request(
    {
        "type": "http",
        "method": "POST",
        "headers": [],
        "client": ("127.0.0.1", 1),
        "scheme": "http",
        "server": ("test", 80),
        "path": "/auth/signup",
        "query_string": b"",
        "root_path": "",
    }
)


async def main() -> int:
    signup = getattr(auth_local.signup, "__wrapped__", auth_local.signup)
    with (
        patch.object(auth_local, "_set_session_cookie"),
        patch.object(members_service, "capture"),
        patch.object(limiter, "enabled", False),
    ):
        async with gated_postgres(Scheduler()) as db:
            await signup(
                REQUEST, SignupRequest(email="admin@example.com", password="correct horse")
            )
            admin_id = (await db.fetch("SELECT id FROM users WHERE email = 'admin@example.com'"))[
                0
            ]["id"]
            token = (await members_service.create_invite(admin_id)).token
            try:
                await signup(
                    REQUEST,
                    SignupRequest(
                        email="admin@example.com", password="correct horse", invite=token
                    ),
                )
                refused = "not refused"
            except HTTPException as error:
                refused = f"{error.status_code} {error.detail['code']}"
            print(f"sign-up with the registered email and a live invite: {refused}")
            spent = (
                await db.fetch("SELECT count(*) AS n FROM auth_invites WHERE used_at IS NOT NULL")
            )[0]["n"]
            print(f"invites spent after the refusal: {spent}")
            second = await signup(
                REQUEST,
                SignupRequest(email="new@example.com", password="correct horse", invite=token),
            )
            print(f"the same invite with a new email: {second.status_code}")
    holds = (
        refused.startswith("403 registration_closed") and spent == 0 and second.status_code == 201
    )
    print("HOLDS: the refusal spent nothing" if holds else "VIOLATED")
    return 0 if holds else 1


sys.exit(asyncio.run(main()))
