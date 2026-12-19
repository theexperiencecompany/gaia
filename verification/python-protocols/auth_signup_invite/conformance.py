"""Replay the invite model on two real signup calls, one Postgres statement at a time.

Real: the signup endpoint function (past its rate limiter), admit_member, redeem_admission, the
repositories, the unit of work, the conditional invite UPDATE, asyncpg and a migrated Postgres
(harness/postgres.py). Stubbed (outputs, not state): the session cookie and the join analytics.
"""

from contextlib import ExitStack
from unittest.mock import patch

from fastapi.responses import JSONResponse
from harness.interleave import ConformanceError, Scheduler, follow
from harness.postgres import PostgresWorld, gated_postgres
from harness.traces import Behaviour, Step
from starlette.requests import Request

from app.api.v1.endpoints import auth_local
from app.api.v1.middleware.rate_limiter import limiter
from app.constants.error_codes import INVITE_INVALID
from app.models.auth_models import SignupRequest
from app.services import members_service
from app.utils.errors import AppError

EMAIL_OF = {"a": "a@example.com", "b": "b@example.com"}
OPERATION = {
    "exists": "pg.select",
    "existsc": "pg.commit",
    "invite": "pg.select auth_invites",
    "invitec": "pg.commit",
    "email": "pg.select users",
    "emailc": "pg.commit",
    "user": "pg.insert users",
    "cred": "pg.insert auth_credentials",
    "redeem": "pg.update auth_invites",
    "commit": "pg.commit",
    "rollback": "pg.rollback",
}
PHASE_AT = {**OPERATION, "waiting": "blocked: pg.update auth_invites", "done": "finished"}
SEEDED_USERS = 1  # the administrator


def _request() -> Request:
    return Request(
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


async def replay(behaviour: Behaviour) -> None:
    """Drive the three real sign-ups through behaviour, checking them against the model after every step."""
    scheduler = Scheduler()
    signup = getattr(auth_local.signup, "__wrapped__", auth_local.signup)
    invite_token = ""

    async def take(step: Step) -> None:
        actor = str(step.arguments[0])
        if step.action != "start":
            await scheduler.step(actor, OPERATION[step.action])
            return
        body = SignupRequest(email=EMAIL_OF[actor], password="correct horse", invite=invite_token)
        await scheduler.spawn(actor, signup(_request(), body))

    async with gated_postgres(scheduler) as db:
        with ExitStack() as stack:
            stack.enter_context(patch.object(auth_local, "_set_session_cookie"))
            stack.enter_context(patch.object(members_service, "capture"))
            stack.enter_context(patch.object(limiter, "enabled", False))
            first = await signup(
                _request(), SignupRequest(email="admin@example.com", password="correct horse")
            )
            assert first.status_code == 201
            admin_id = (await db.fetch("SELECT id FROM users WHERE email = 'admin@example.com'"))[
                0
            ]["id"]
            invite_token = (await members_service.create_invite(admin_id)).token
            try:
                await follow(behaviour, take, lambda state: _check(state, db, scheduler))
            finally:
                await scheduler.close()


async def _check(state: dict[str, object], db: PostgresWorld, scheduler: Scheduler) -> None:
    users = (await db.fetch("SELECT count(*) AS n FROM users"))[0]["n"]
    credentials = (await db.fetch("SELECT count(*) AS n FROM auth_credentials"))[0]["n"]
    used = (await db.fetch("SELECT count(*) AS n FROM auth_invites WHERE used_at IS NOT NULL"))[0][
        "n"
    ]
    _expect("committed users", SEEDED_USERS + int(state["users_n"]), users)  # type: ignore[call-overload]
    _expect("committed credentials", 1 + int(state["creds_n"]), credentials)  # type: ignore[call-overload]
    _expect("the invite is spent", state["spent"], used == 1)
    phases = state["phase"]
    assert isinstance(phases, dict)
    answers = state["answer"]
    assert isinstance(answers, dict)
    for actor, phase in phases.items():
        if phase == "done":
            _expect(f"{actor}'s answer", answers[actor], _answer(scheduler.outcome(actor)))
        if phase != "idle":
            _expect(f"{actor} is at", PHASE_AT[str(phase)], scheduler.at(actor))


def _answer(outcome: object) -> str:
    if isinstance(outcome, JSONResponse):
        return "created" if outcome.status_code == 201 else f"status {outcome.status_code}"
    if isinstance(outcome, AppError):
        return "invalid" if outcome.code == INVITE_INVALID else repr(outcome)
    return repr(outcome)


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
