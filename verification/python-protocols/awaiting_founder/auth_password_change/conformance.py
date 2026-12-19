"""Replay the password-change model on two real change_password calls, one Postgres statement at a time.

Real: the change_password endpoint function (past its rate limiter and its dependencies), bcrypt
verification and hashing, the credentials repository, asyncpg and a migrated Postgres
(harness/postgres.py). Stubbed (outputs, not state): the session cookie it sets.
"""

from contextlib import ExitStack
from unittest.mock import patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.postgres import gated_postgres
from harness.traces import Behaviour, Step
from starlette.requests import Request

from app.api.v1.endpoints import auth_local
from app.api.v1.middleware.rate_limiter import limiter
from app.models.auth_models import ChangePasswordRequest, SignupRequest
from app.utils.password_hashing import verify_password

PASSWORDS = {"P0": "correct horse", "P1": "battery staple", "P2": "purple monkey"}
NEW_OF = {"c1": "P1", "c2": "P2"}
OPERATION = {
    "read": "pg.select auth_credentials",
    "readc": "pg.commit",
    "write": "pg.update auth_credentials",
    "commit": "pg.commit",
}
PHASE_AT = {**OPERATION, "waiting": "blocked: pg.update auth_credentials", "done": "finished"}


def _request() -> Request:
    return Request(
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


async def replay(behaviour: Behaviour) -> None:
    """Drive the two real changes through behaviour, checking them against the model after every step."""
    scheduler = Scheduler()
    signup = getattr(auth_local.signup, "__wrapped__", auth_local.signup)
    change = getattr(auth_local.change_password, "__wrapped__", auth_local.change_password)
    identified: dict[str, str] = {}
    user_id = ""

    async def take(step: Step) -> None:
        actor = str(step.arguments[0])
        if step.action != "start":
            await scheduler.step(actor, OPERATION[step.action])
            return
        body = ChangePasswordRequest(
            current_password=PASSWORDS["P0"], new_password=PASSWORDS[NEW_OF[actor]]
        )
        await scheduler.spawn(actor, change(_request(), body, user_id=user_id, _user=None))  # type: ignore[arg-type]

    def which_password(password_hash: str) -> str:
        if password_hash not in identified:
            identified[password_hash] = next(
                name for name, plain in PASSWORDS.items() if verify_password(plain, password_hash)
            )
        return identified[password_hash]

    async def check(state: dict[str, object]) -> None:
        rows = await db.fetch(
            "SELECT password_hash FROM auth_credentials WHERE user_id = $1", user_id
        )
        _expect("the stored password", state["stored"], which_password(rows[0]["password_hash"]))
        phases = state["phase"]
        assert isinstance(phases, dict)
        for actor, phase in phases.items():
            if phase != "idle":
                _expect(f"{actor} is at", PHASE_AT[str(phase)], scheduler.at(actor))

    async with gated_postgres(scheduler) as db:
        with ExitStack() as stack:
            stack.enter_context(patch.object(auth_local, "_set_session_cookie"))
            stack.enter_context(patch.object(limiter, "enabled", False))
            await signup(_request(), SignupRequest(email="a@example.com", password=PASSWORDS["P0"]))
            user_id = (await db.fetch("SELECT id FROM users"))[0]["id"]
            try:
                await follow(behaviour, take, check)
            finally:
                await scheduler.close()


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
