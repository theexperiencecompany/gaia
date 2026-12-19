"""Replay the first-sign-up model on two real signup calls, one Postgres statement at a time.

Real: the signup endpoint function (past its rate limiter), admit_member, the repositories, the
unit of work, the partial unique index on the admin slot, asyncpg and a migrated Postgres
(harness/postgres.py). Stubbed (outputs, not state): the session cookie it sets.
"""

from contextlib import ExitStack
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from harness.interleave import ConformanceError, Scheduler, follow
from harness.postgres import PostgresWorld, gated_postgres
from harness.traces import Behaviour, Step
from starlette.requests import Request

from app.api.v1.endpoints import auth_local
from app.api.v1.middleware.rate_limiter import limiter
from app.constants.error_codes import REGISTRATION_CLOSED
from app.models.auth_models import SignupRequest

EMAIL_OF = {"a": "a@example.com", "b": "b@example.com"}
OPERATION = {
    "exists": "pg.select",
    "existsc": "pg.commit",
    "policy": "pg.select instance_settings",
    "policyc": "pg.commit",
    "email": "pg.select users",
    "emailc": "pg.commit",
    "user": "pg.insert users",
    "cred": "pg.insert auth_credentials",
    "commit": "pg.commit",
    "rollback": "pg.rollback",
}
PHASE_AT = {**OPERATION, "waiting": "blocked: pg.insert auth_credentials", "done": "finished"}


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
    """Drive the two real sign-ups through behaviour, checking them against the model after every step."""
    scheduler = Scheduler()
    # The rate limiter is the route's wrapper, not the sign-up; call the function under it.
    signup = getattr(auth_local.signup, "__wrapped__", auth_local.signup)

    async def take(step: Step) -> None:
        actor = str(step.arguments[0])
        if step.action != "start":
            await scheduler.step(actor, OPERATION[step.action])
            return
        body = SignupRequest(email=EMAIL_OF[actor], password="correct horse")
        await scheduler.spawn(actor, signup(_request(), body))

    async with gated_postgres(scheduler) as db:
        with ExitStack() as stack:
            stack.enter_context(patch.object(auth_local, "_set_session_cookie"))
            stack.enter_context(patch.object(limiter, "enabled", False))
            try:
                await follow(behaviour, take, lambda state: _check(state, db, scheduler))
            finally:
                await scheduler.close()


async def _check(state: dict[str, object], db: PostgresWorld, scheduler: Scheduler) -> None:
    users = await db.fetch("SELECT count(*) AS n FROM users")
    credentials = await db.fetch("SELECT count(*) AS n FROM auth_credentials")
    _expect("committed users", state["users_n"], users[0]["n"])
    _expect("committed credentials", state["creds_n"], credentials[0]["n"])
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
    if isinstance(outcome, HTTPException) and outcome.status_code == 403:
        return "closed" if outcome.detail["code"] == REGISTRATION_CLOSED else str(outcome.detail)  # type: ignore[index]
    return repr(outcome)


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
