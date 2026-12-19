"""Two password changes made with the same current password both succeed; the later one wins.

Run from the repo root, under `bash scripts/ci/test-services.sh exec --`:
  uv run --frozen --package gaia --group verification python verification/python-protocols/awaiting_founder/auth_password_change/repro.py
Real: the change_password endpoint function, bcrypt, the credentials repository and a migrated Postgres.
The two requests are paused at their Postgres statements by the verification harness so that both read
the credential before either writes: the order two tabs, a retry or a stolen old password give.
"""

import asyncio
from pathlib import Path
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[4] / "apps" / "api"))
sys.path.insert(0, str(HERE.parents[2]))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

# isort: split
from harness.interleave import Scheduler
from harness.postgres import gated_postgres
from starlette.requests import Request

from app.api.v1.endpoints import auth_local
from app.api.v1.middleware.rate_limiter import limiter
from app.models.auth_models import ChangePasswordRequest, SignupRequest
from app.utils.password_hashing import verify_password

OLD, FIRST, SECOND = "correct horse", "battery staple", "purple monkey"
REQUEST = Request(
    {
        "type": "http",
        "method": "PATCH",
        "headers": [],
        "client": ("127.0.0.1", 1),
        "scheme": "http",
        "server": ("test", 80),
        "path": "/auth/password",
        "query_string": b"",
        "root_path": "",
    }
)


async def run_to_end(scheduler: Scheduler, actor: str) -> None:
    while (at := scheduler.at(actor)) != "finished":
        await scheduler.step(actor, at)


async def main() -> int:
    signup = getattr(auth_local.signup, "__wrapped__", auth_local.signup)
    change = getattr(auth_local.change_password, "__wrapped__", auth_local.change_password)
    scheduler = Scheduler()
    with patch.object(auth_local, "_set_session_cookie"), patch.object(limiter, "enabled", False):
        async with gated_postgres(scheduler) as db:
            await signup(REQUEST, SignupRequest(email="a@example.com", password=OLD))
            user_id = (await db.fetch("SELECT id FROM users"))[0]["id"]
            for name, new in (("first", FIRST), ("second", SECOND)):
                body = ChangePasswordRequest(current_password=OLD, new_password=new)
                await scheduler.spawn(name, change(REQUEST, body, user_id=user_id, _user=None))
                await scheduler.step(name, "pg.select auth_credentials")
                await scheduler.step(name, "pg.commit")
            for name in ("first", "second"):
                await run_to_end(scheduler, name)
                print(f"{name} change answered: {scheduler.outcome(name).status_code}")
            row = (await db.fetch("SELECT password_hash, token_version FROM auth_credentials"))[0]
    for label, plain in (("old", OLD), ("first new", FIRST), ("second new", SECOND)):
        print(
            f"stored password accepts the {label} password: {verify_password(plain, row['password_hash'])}"
        )
    print(f"token_version: {row['token_version']} (two changes, one bump)")
    both = verify_password(SECOND, row["password_hash"])
    print(
        "REPRODUCED: a change verified against a password that was no longer current replaced the new one"
        if both
        else "not reproduced"
    )
    return 0 if both else 1


sys.exit(asyncio.run(main()))
